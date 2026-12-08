# -*- coding: utf-8 -*-
"""用 PyAV（FFmpeg 的 DirectShow 输入）抓采集卡。

为什么还要第三条路：这台机器上 OpenCV 的两个后端对 HCL-UC300L 都不稳——
DSHOW 出纯黑帧，MSMF 读几帧就卡死。而 FFmpeg 的 dshow 输入和 OBS 用的是同一套
成熟实现，能把这卡协商成 1920×1080 YUYV422 正常出帧。

设备名就是 DirectShow 里显示的名字（设备管理器/系统相机列表里的名字），
比如 "HCL-UC300L"、"OBS Virtual Camera"。
"""
from __future__ import annotations


class AvCapture:
    """和 cv2.VideoCapture 同接口：read() / release() / get() / isOpened()。"""

    def __init__(self, device: str, width: int = 1920, height: int = 1080,
                 fps: int = 30, log=print):
        import av

        self._av = av
        options = {
            "video_size": f"{width}x{height}",
            "framerate": str(fps),
            "rtbufsize": "256M",
        }
        self._container = av.open(f"video={device}", format="dshow", options=options)
        self._stream = self._container.streams.video[0]
        self._gen = self._container.decode(video=0)
        w = self._stream.codec_context.width
        h = self._stream.codec_context.height
        log(f"[cap] PyAV 打开「{device}」：{w}x{h} {self._stream.format.name if self._stream.format else ''}")

    def isOpened(self) -> bool:  # noqa: N802 - 对齐 cv2
        return True

    def get(self, prop) -> float:
        return 0.0

    def read(self):
        try:
            frame = next(self._gen)
            return True, frame.to_ndarray(format="bgr24")
        except StopIteration:
            return False, None
        except Exception:  # noqa: BLE001 - 设备掉线时这里会抛，交给上层重开
            return False, None

    def release(self) -> None:
        try:
            self._container.close()
        except Exception:  # noqa: BLE001
            pass
