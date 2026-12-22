import os
import threading
from collections import OrderedDict
from typing import Optional
import win32gui
import win32ui
import win32api
import win32con
from PIL import Image

_MAX_CACHE_SIZE = 128
_icon_cache_lock = threading.Lock()
_icon_cache: "OrderedDict[tuple, Image.Image]" = OrderedDict()


def get_app_icon(exe_path: str, size: int = 32) -> Optional[Image.Image]:
    """Extract the icon from a Windows executable and return a PIL Image."""
    if not exe_path or not os.path.exists(exe_path):
        return None

    large = None
    small = None
    try:
        large, small = win32gui.ExtractIconEx(exe_path, 0)
    except Exception:
        return None

    screen_dc = None
    mem_dc = None
    hbmp = None
    old_obj = None
    try:
        if not large:
            return None

        hicon = large[0]
        ico_x = win32api.GetSystemMetrics(win32con.SM_CXICON)

        screen_dc = win32gui.GetDC(0)
        hdc = win32ui.CreateDCFromHandle(screen_dc)
        hbmp = win32ui.CreateBitmap()
        hbmp.CreateCompatibleBitmap(hdc, ico_x, ico_x)
        mem_dc = hdc.CreateCompatibleDC()
        old_obj = mem_dc.SelectObject(hbmp)

        win32gui.DrawIconEx(
            mem_dc.GetSafeHdc(), 0, 0, hicon, ico_x, ico_x, 0, None, win32con.DI_NORMAL
        )

        bmpstr = hbmp.GetBitmapBits(True)
        img = Image.frombuffer("RGBA", (ico_x, ico_x), bmpstr, "raw", "BGRA", 0, 1)
        return img.resize((size, size), Image.Resampling.LANCZOS)
    except Exception:
        return None
    finally:
        if mem_dc is not None:
            if old_obj is not None:
                try:
                    mem_dc.SelectObject(old_obj)
                except Exception:
                    pass
            try:
                mem_dc.DeleteDC()
            except Exception:
                pass
        if hbmp is not None:
            try:
                win32gui.DeleteObject(hbmp.GetHandle())
            except Exception:
                pass
        # Screen DC from GetDC(0) must ONLY be released with ReleaseDC (never DeleteDC).
        if screen_dc is not None:
            try:
                win32gui.ReleaseDC(0, screen_dc)
            except Exception:
                pass
        for handle_list in (large, small):
            if handle_list:
                for h in handle_list:
                    try:
                        win32gui.DestroyIcon(h)
                    except Exception:
                        pass


def get_cached_icon(exe_path: str, size: int = 32) -> Optional[Image.Image]:
    """Return a bounded-LRU cached PIL Image; never permanently caches extraction failures."""
    if not exe_path:
        return None

    cache_key = (exe_path, size)
    with _icon_cache_lock:
        if cache_key in _icon_cache:
            _icon_cache.move_to_end(cache_key)
            return _icon_cache[cache_key]

    pil_img = get_app_icon(exe_path, size)
    if pil_img is None:
        return None

    with _icon_cache_lock:
        _icon_cache[cache_key] = pil_img
        _icon_cache.move_to_end(cache_key)
        while len(_icon_cache) > _MAX_CACHE_SIZE:
            _icon_cache.popitem(last=False)
    return pil_img
