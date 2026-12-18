"""Offline Windows harness. Only sends messages to the launched child window."""

import ctypes as c
import time
from ctypes import wintypes as wt
from pathlib import Path

import psutil
from PIL import Image

out = Path(__file__).resolve().parents[1] / "results"

u = c.windll.user32
g = c.windll.gdi32
u.SetProcessDPIAware()
clock = time.perf_counter
sleep = time.sleep
P = c.c_void_p
for f in [u.GetDC, g.CreateCompatibleDC, g.CreateCompatibleBitmap, g.SelectObject]:
    f.restype = P


class Window:
    def __init__(self, app, meter=False):
        self.name = app
        self.start = clock()
        self.p = psutil.Popen(
            [str(out / (app + ".exe"))] + (["--meter"] if meter else []), cwd=out
        )
        try:
            self.h = None

            @c.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
            def enum(h, _):
                pid = wt.DWORD()
                u.GetWindowThreadProcessId(P(h), c.byref(pid))
                if (
                    pid.value == self.p.pid
                    and u.IsWindowVisible(P(h))
                    and u.GetWindowTextLengthW(P(h)) > 0
                ):
                    self.h = P(h)
                return True

            while not self.h:
                u.EnumWindows(enum, 0)
                assert self.p.poll() is None, (app, self.p.returncode)
                if clock() - self.start > 10:
                    raise TimeoutError(app)
                sleep(0.002)
            self.bounds()
        except:
            if self.p.poll() is None:
                self.p.terminate()
            self.p.wait()
            raise

    def bounds(self):
        a = wt.RECT()
        u.GetClientRect(self.h, c.byref(a))
        self.w, self.hgt = a.right, a.bottom
        pt = wt.POINT()
        u.ClientToScreen(self.h, c.byref(pt))
        self.x, self.y = pt.x, pt.y

    def resize(self, w, h):
        r = wt.RECT()
        u.GetWindowRect(self.h, c.byref(r))
        u.SetWindowPos(
            self.h,
            None,
            0,
            0,
            r.right - r.left - self.w + w,
            r.bottom - r.top - self.hgt + h,
            6,
        )
        sleep(0.35)
        self.bounds()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.p.poll() is None:
            u.PostMessageW(self.h, 16, 0, 0)
            try:
                self.p.wait(timeout=2)
            except psutil.TimeoutExpired:
                self.p.terminate()
                self.p.wait()

    def send(self, m, w=0, l=0):
        u.PostMessageW(self.h, m, w, l)

    def mouse(self, x, y, action=0x200, held=0):
        self.send(action, held, (y << 16) | x)

    def click(self, x, y):
        self.mouse(x, y)
        self.mouse(x, y, 513, 1)
        self.mouse(x, y, 514)
        sleep(0.22)

    def wheel(self, delta, x=850, y=400):
        self.mouse(x, y)
        self.send(0x20A, (delta & 65535) << 16, ((self.y + y) << 16) | (self.x + x))

    def key(self, k):
        scan = u.MapVirtualKeyW(k, 0)
        self.send(256, k, (scan << 16) | 1)
        sleep(0.025)
        self.send(257, k, (scan << 16) | 0xC0000001)

    def shot(self, suffix=None):
        w, h = self.w, self.hgt
        dc = P(u.GetDC(self.h))
        temp = P(g.CreateCompatibleDC(dc))
        bmp = P(g.CreateCompatibleBitmap(dc, w, h))
        orig = P(g.SelectObject(temp, bmp))
        try:
            assert u.PrintWindow(self.h, temp, 3)
            head = (c.c_long * 10)(40, w, -h, 0x200001)
            data = c.create_string_buffer(w * h * 4)
            assert g.GetDIBits(temp, bmp, 0, h, data, c.byref(head), 0) == h
            im = Image.frombytes("RGB", (w, h), data.raw, "raw", "BGRX")
            if suffix:
                im.save(out / (self.name + "-" + suffix + ".png"))
            return im
        finally:
            g.SelectObject(temp, orig)
            g.DeleteObject(bmp)
            g.DeleteDC(temp)
            u.ReleaseDC(self.h, dc)
