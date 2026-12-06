"""Create a timed, downloadable shot list from a workspace member's script."""

import io
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from typing import Annotated

import pymupdf
from fastapi import APIRouter, Depends, HTTPException, Response
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import platform_core as core

router = APIRouter(prefix="/storyboards", tags=["storyboards"])
_render_slots = BoundedSemaphore(2)


class Storyboard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenes: list[str] = Field(min_length=1, max_length=12)
    seconds_per_scene: int = Field(default=3, ge=1, le=5, strict=True)

    @field_validator("scenes")
    @classmethod
    def validate_scenes(cls, scenes: list[str]) -> list[str]:
        result = []
        for scene in scenes:
            scene = scene.strip()
            if not 1 <= len(scene) <= 80 or not scene.isprintable():
                raise ValueError("每个镜头需包含 1 至 80 个可打印字符")
            result.append(scene)
        return result


def compose_shot(scene: str) -> Image.Image:
    """Draw an establishing shot, portrait, or two-shot from the script's shot cue."""
    cue = scene.replace("：", ":", 1).partition(":")[0].strip()
    stage = Image.new("RGB", (688, 168), "#a4c1bc")
    draw = ImageDraw.Draw(stage)
    draw.rectangle((0, 116, 688, 168), fill="#607e7e")

    def portrait(x: int, y: int, radius: int, facing: int):
        # The nose and shoulder line indicate which way the subject is looking.
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill="#28454b")
        draw.polygon([(x + facing * radius, y - radius // 4),
                      (x + facing * (radius + radius // 4), y + radius // 3),
                      (x, y + radius // 2)], fill="#28454b")
        draw.ellipse((x - 2 * radius, y + radius, x + 2 * radius, y + 5 * radius),
                     fill="#34585c")

    if cue in {"远景", "全景"}:
        draw.ellipse((490, 12, 543, 65), fill="#edd8a9")
        draw.polygon([(0, 95), (105, 43), (164, 71), (252, 26), (390, 112),
                      (493, 68), (688, 114), (688, 130), (0, 130)], fill="#6e9191")
        draw.polygon([(0, 116), (152, 87), (342, 123), (522, 88), (688, 108),
                      (688, 169), (0, 169)], fill="#4e7072")
        draw.polygon([(336, 117), (350, 117), (456, 168), (246, 168)], fill="#b7b498")
        portrait(356, 123, 5, 1)
    elif cue in {"特写", "近景"}:
        portrait(288, 63, 60, 1)
    elif cue in {"对话", "双人"}:
        portrait(205, 68, 33, 1)
        portrait(484, 73, 31, -1)
    else:
        portrait(344, 85, 22, 1)
    return stage


def render_video(board: Storyboard, directory: Path) -> bytes:
    # MuPDF already bundles a CJK typeface, including in the slim service image.
    font_data = pymupdf.Font("cjk").buffer
    text_font = ImageFont.truetype(io.BytesIO(font_data), 27)
    label_font = ImageFont.truetype(io.BytesIO(font_data), 22)
    total = len(board.scenes)
    seconds = board.seconds_per_scene
    for index, scene in enumerate(board.scenes):
        frame = Image.new("RGB", (768, 432), "#132c32")
        draw = ImageDraw.Draw(frame)
        frame.paste(compose_shot(scene), (40, 54))
        draw.text((40, 11), f"镜头  {index + 1:02d} / {total:02d}", fill="#91ddd0", font=label_font)
        draw.text((728, 11), f"{index * seconds} – {(index + 1) * seconds} 秒",
                  anchor="ra", fill="#c0cecc", font=label_font)
        lines = [""]
        for char in scene:
            if text_font.getlength(lines[-1] + char) > 688:
                lines.append("")
            lines[-1] += char
        y = 226 + (150 - len(lines) * 36) // 2
        for line in lines:
            draw.text((40, y), line, fill="#f4f4e9", font=text_font)
            y += 36
        draw.rectangle((40, 390, 728, 394), fill="#395457")
        draw.rectangle((40, 390, 40 + 688 * (index + 1) // total, 394), fill="#91ddd0")
        frame.save(directory / f"shot{index:02}.png")

    output = directory / "storyboard.mp4"
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-loglevel", "error", "-framerate", f"1/{seconds}",
            "-i", str(directory / "shot%02d.png"), "-vf", "fps=12",
            "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(output),
        ],
        capture_output=True, check=True, timeout=30,
    )
    return output.read_bytes()


@router.post("/render", response_class=Response, responses={200: {"content": {"video/mp4": {}}}})
def render(board: Storyboard, _ctx: Annotated[core.Context, Depends(core.context)]):
    if not _render_slots.acquire(blocking=False):
        raise HTTPException(429, "分镜渲染繁忙，请稍后重试", headers={"Retry-After": "5"})
    try:
        with TemporaryDirectory(prefix="agentos-shot-") as directory:
            movie = render_video(board, Path(directory))
        return Response(movie, media_type="video/mp4", headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": 'inline; filename="storyboard.mp4"',
        })
    except FileNotFoundError as exc:
        raise HTTPException(503, "视频编码器未就绪，请联系管理员") from exc
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(503, "视频编码超时，请减少镜头数量后重试") from exc
    except subprocess.CalledProcessError as exc:
        raise HTTPException(503, "视频编码失败，请检查 FFmpeg 的 H.264 编码支持") from exc
    finally:
        _render_slots.release()
