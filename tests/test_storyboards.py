import json
import subprocess

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import storyboards


def test_authenticated_script_renders_playable_distinct_shots(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    app = FastAPI()
    app.include_router(storyboards.router, prefix="/api")
    url = "/api/storyboards/render"
    payload = {"scenes": ["远景：走进车站。", "特写：走进车站。", "对话：走进车站。", "走进车站。"], "seconds_per_scene": 2}
    with TestClient(app) as client:
        assert client.post(url, json=payload).status_code == 401
        headers = {"Authorization": "Bearer dev-alice"}
        for scenes in ([], ["空"] * 13, [" "], ["霜" * 81]):
            assert client.post(url, headers=headers, json={"scenes": scenes}).status_code == 422
        movie = client.post(url, headers=headers, json=payload)
    assert movie.status_code == 200 and movie.headers["content-type"] == "video/mp4"
    path = tmp_path / "movie.mp4"
    path.write_bytes(movie.content)
    probe = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,duration",
        "-of", "json", str(path),
    ])
    stream, = json.loads(probe)["streams"]
    assert stream["codec_name"] == "h264" and float(stream["duration"]) == 8
    assert (stream["width"], stream["height"]) == (768, 432)
    # Decode a frame within each shot. Crop only the illustration, excluding all captions and frame numbers.
    def frame(second):
        return subprocess.check_output([
            "ffmpeg", "-loglevel", "error", "-ss", str(second), "-i", str(path),
            "-vf", "crop=688:168:40:54,scale=86:21", "-vframes", "1", "-c:v", "rawvideo",
            "-threads", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-",
        ])
    shots = [frame(second) for second in (1, 3, 5, 7)]
    for index, first in enumerate(shots):
        for second in shots[index + 1:]:
            # Ignore ordinary H.264 rounding differences between still frames.
            assert sum(abs(a - b) > 15 for a, b in zip(first, second)) > len(first) // 20
