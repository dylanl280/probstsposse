"""Drives headless Edge or Chrome, so the site can be tested without Node or any package.

Talks to the browser's DevTools protocol over a plain WebSocket. Unlike --screenshot on
the command line, this gives exact viewport sizes (down to 320px), waits for the page to
finish drawing, and works while the browser is open for everyday use.

Set POSSE_BROWSER to the browser's path if it isn't found automatically.
"""

import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome", "chromium", "microsoft-edge",
)

# Answers for the page's requests, so tests never depend on the network or use up GitHub's
# hourly limit. An answer is JSON data, an HTTP error number, or "silent" to never answer.
# A test can change them while the page is open, through window.fakeAnswers
FAKE_FETCH = """(() => {
  const answers = window.fakeAnswers = %s, realFetch = window.fetch, realTimeout = window.setTimeout;
  window.githubCalls = 0;
  window.fetch = async (url, options) => {
    const name = String(url).includes("api.github.com") ? "github" : /data\\/(\\w+)\\.json/.exec(url)?.[1];
    if (name === "github") window.githubCalls++;
    if (!(name in answers)) return realFetch(url, options);
    const answer = answers[name];
    if (answer === "silent") {
      return new Promise((_, reject) => options.signal?.addEventListener("abort", () => reject(options.signal.reason)));
    }
    return typeof answer === "number" ? new Response("{}", { status: answer }) : new Response(JSON.stringify(answer));
  };
  if (%s) window.setTimeout = (run, wait, ...rest) => realTimeout(run, wait >= 5000 ? wait / 100 : wait, ...rest);
})()"""


def find_browser():
    wanted = os.environ.get("POSSE_BROWSER")
    for name in (wanted,) if wanted else CANDIDATES:
        path = shutil.which(name) or (name if Path(name).is_file() else None)
        if path:
            return path
    return None


class PageError(Exception):
    """The page threw an error or never finished drawing."""


class Browser:
    def __init__(self):
        self.profile = tempfile.mkdtemp(prefix="posse-browser-")
        self.process = self.socket = None
        self.last_id, self.events, self.fake_id = 0, [], None
        try:
            self._start()
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _start(self):
        self.process = subprocess.Popen(
            [find_browser(), "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self.profile}",
             "--no-first-run", "--hide-scrollbars", "--mute-audio", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file = Path(self.profile) / "DevToolsActivePort"

        def read_port():
            try:
                return port_file.read_text().split("\n")[0]
            except (FileNotFoundError, PermissionError):   # not there yet, or still being written
                return None

        port = self._poll(read_port, "the browser to start")

        def first_page():
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as reply:
                return next((t["webSocketDebuggerUrl"] for t in json.load(reply) if t["type"] == "page"), None)

        address, path = self._poll(first_page, "a browser tab")[len("ws://"):].split("/", 1)
        self.socket = socket.create_connection(("127.0.0.1", int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.socket.sendall((f"GET /{path} HTTP/1.1\r\nHost: {address}\r\nUpgrade: websocket\r\n"
                             f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                             "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        reply = b""
        while not reply.endswith(b"\r\n\r\n"):
            reply += self._read(1)
        for domain in ("Page", "Runtime"):
            self.send(f"{domain}.enable")
        self.fake()

    def close(self):
        if self.socket:
            try:
                self.send("Browser.close")
            except (OSError, RuntimeError):
                pass
            self.socket.close()
        if self.process:
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        shutil.rmtree(self.profile, ignore_errors=True)

    @staticmethod
    def _poll(check, what, seconds=20):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            result = check()
            if result:
                return result
            time.sleep(0.05)
        raise PageError(f"gave up waiting for {what}")

    # ---------- WebSocket ----------
    def _read(self, size):
        data = b""
        while len(data) < size:
            part = self.socket.recv(size - len(data))
            if not part:
                raise ConnectionError("the browser closed the connection")
            data += part
        return data

    def _receive(self):
        data = b""
        while True:
            first, second = self._read(2)
            size = second & 127
            if size == 126:
                size, = struct.unpack(">H", self._read(2))
            elif size == 127:
                size, = struct.unpack(">Q", self._read(8))
            data += self._read(size)
            if first & 128:   # last frame of the message
                return json.loads(data)

    def send(self, method, **params):
        """Runs a DevTools command and returns its result."""
        self.last_id += 1
        body = json.dumps({"id": self.last_id, "method": method, "params": params}).encode()
        if len(body) < 126:
            size = bytes([128 | len(body)])
        elif len(body) < 65536:
            size = bytes([128 | 126]) + struct.pack(">H", len(body))
        else:
            size = bytes([128 | 127]) + struct.pack(">Q", len(body))
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(body))
        self.socket.sendall(b"\x81" + size + mask + masked)
        while True:
            message = self._receive()
            if message.get("id") != self.last_id:
                self.events.append(message)
            elif "error" in message:
                raise RuntimeError(f"{method}: {message['error']['message']}")
            else:
                return message["result"]

    # ---------- the page ----------
    def js(self, code):
        """Runs `code` as the body of an async function in the page and returns its result."""
        reply = self.send("Runtime.evaluate", expression=f"(async () => {{ {code} }})()",
                          awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in reply:
            details = reply["exceptionDetails"]
            raise PageError(details.get("exception", {}).get("description", details["text"]))
        return reply["result"].get("value")

    def wait_for(self, expression, seconds=10):
        """Waits until a JavaScript expression is true."""
        self._poll(lambda: self.js(f"return Boolean({expression})"), expression, seconds)

    def fake(self, github=403, fast=False, **files):
        """From the next open(): fake(castaways={...}, draft={...}) replaces those data files.
        GitHub's API refuses unless given another answer. `fast` makes the page's waits of
        5 seconds or more 100 times shorter."""
        if self.fake_id:
            self.send("Page.removeScriptToEvaluateOnNewDocument", identifier=self.fake_id)
        self.fake_id = self.send("Page.addScriptToEvaluateOnNewDocument",
                                 source=FAKE_FETCH % (json.dumps({"github": github, **files}),
                                                      json.dumps(fast)))["identifier"]

    def size(self, width, height=800):
        self.send("Emulation.setDeviceMetricsOverride", width=width, height=height,
                  deviceScaleFactor=1, mobile=False)

    def reduced_motion(self, on):
        self.send("Emulation.setEmulatedMedia", features=[
            {"name": "prefers-reduced-motion", "value": "reduce" if on else "no-preference"}])

    def open(self, url, until=".standings__table"):
        """Loads the page and waits until the standings are drawn and the fonts are in."""
        self.events.clear()
        # Leaving first means the old page can't be mistaken for the new one
        self.send("Page.navigate", url="about:blank")
        self.wait_for("location.href === 'about:blank'")
        self.send("Page.navigate", url=url)
        self.wait_for(f"document.readyState === 'complete' && document.querySelector({json.dumps(until)})", 20)
        self.js("await document.fonts.ready")
        self.check_errors()

    def check_errors(self):
        for event in self.events:
            if event.get("method") == "Runtime.exceptionThrown":
                details = event["params"]["exceptionDetails"]
                raise PageError(details.get("exception", {}).get("description", details["text"]))

    def press(self, key):
        code = {"Tab": 9, "Enter": 13, "Escape": 27}[key]
        for kind in ("rawKeyDown", "keyUp"):
            self.send("Input.dispatchKeyEvent", type=kind, key=key, code=key, windowsVirtualKeyCode=code)

    def screenshot(self, path, full_page=False):
        reply = self.send("Page.captureScreenshot", format="png", captureBeyondViewport=full_page)
        Path(path).write_bytes(base64.b64decode(reply["data"]))
