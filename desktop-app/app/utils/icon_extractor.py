import os
from typing import Optional, Dict
import win32gui
import win32ui
import win32api
import win32con
from PIL import Image

import threading

_icon_cache_lock = threading.Lock()
_icon_cache: Dict[tuple, Image.Image] = {}

def get_app_icon(exe_path: str, size: int = 32) -> Optional[Image.Image]:
    """Extracts the icon from a Windows executable and returns a PIL Image."""
    if not os.path.exists(exe_path):
        return None
        
    try:
        large, small = win32gui.ExtractIconEx(exe_path, 0)
    except Exception:
        return None

    screen_dc = None
    hdc = None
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
        
        # Use DrawIconEx to ensure alpha channel is preserved if possible
        win32gui.DrawIconEx(mem_dc.GetSafeHdc(), 0, 0, hicon, ico_x, ico_x, 0, None, win32con.DI_NORMAL)
        
        bmpstr = hbmp.GetBitmapBits(True)
        img = Image.frombuffer("RGBA", (ico_x, ico_x), bmpstr, "raw", "BGRA", 0, 1)
        return img.resize((size, size), Image.Resampling.LANCZOS)
    except Exception:
        return None
    finally:
        # Crucial GDI cleanup to prevent resource leaks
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
        if hdc is not None:
            try:
                hdc.DeleteDC()
            except Exception:
                pass
        if screen_dc is not None:
            try:
                win32gui.ReleaseDC(0, screen_dc)
            except Exception:
                pass
        if large:
            for h in large:
                try:
                    win32gui.DestroyIcon(h)
                except Exception:
                    pass
        if small:
            for h in small:
                try:
                    win32gui.DestroyIcon(h)
                except Exception:
                    pass

def get_cached_icon(exe_path: str, size: int = 32) -> Optional[Image.Image]:
    """Returns a cached PIL Image of the app icon."""
    if not exe_path:
        return None
        
    cache_key = (exe_path, size)
    
    with _icon_cache_lock:
        if cache_key in _icon_cache:
            return _icon_cache[cache_key]
            
    # Extract outside the lock to avoid blocking other threads during slow OS calls
    pil_img = get_app_icon(exe_path, size)
    
    with _icon_cache_lock:
        if cache_key not in _icon_cache:
            _icon_cache[cache_key] = pil_img
        return _icon_cache[cache_key]
