#!/usr/bin/env python
"""Small ffprobe-compatible metadata bridge for the ComfyUI Python environment."""

import json
import sys
from fractions import Fraction
from pathlib import Path

import av
from PIL import Image


def option_value(args, name):
    try:
        index = args.index(name)
    except ValueError:
        return None
    return args[index + 1] if index + 1 < len(args) else None


def entries_from_option(value):
    if not value or "=" not in value:
        return []
    _, fields = value.split("=", 1)
    return [field for field in fields.split(",") if field]


def fraction_value(value):
    if value is None:
        return "0/0"
    try:
        rate = Fraction(value).limit_denominator()
        return f"{rate.numerator}/{rate.denominator}"
    except (TypeError, ValueError, ZeroDivisionError):
        return "0/0"


def stream_rows(path):
    try:
        with av.open(str(path)) as container:
            rows = []
            for stream in container.streams:
                frame_rate = getattr(stream, "average_rate", None)
                real_frame_rate = getattr(stream, "base_rate", None) or frame_rate
                rows.append({
                    "index": stream.index,
                    "codec_type": stream.type,
                    "width": getattr(stream, "width", None),
                    "height": getattr(stream, "height", None),
                    "avg_frame_rate": fraction_value(frame_rate),
                    "r_frame_rate": fraction_value(real_frame_rate),
                    "sample_rate": getattr(stream, "rate", None),
                })
            return rows
    except (av.error.FFmpegError, OSError, ValueError):
        try:
            with Image.open(path) as image:
                return [{
                    "index": 0,
                    "codec_type": "video",
                    "width": image.width,
                    "height": image.height,
                    "avg_frame_rate": "25/1",
                    "r_frame_rate": "25/1",
                    "sample_rate": None,
                }]
        except (OSError, ValueError):
            raise


def main(args):
    if "-version" in args or "--version" in args:
        print("ffprobe from ComfyUI embedded Python")
        return 0
    input_path = Path(args[-1]) if args else None
    if input_path is None or input_path.name.startswith("-"):
        print("ffprobe: input file is required", file=sys.stderr)
        return 1
    rows = stream_rows(input_path)
    selected = option_value(args, "-select_streams")
    if selected:
        stream_kind, _, stream_index = selected.partition(":")
        stream_kind = {"v": "video", "a": "audio", "s": "subtitle"}.get(stream_kind, stream_kind)
        rows = [row for row in rows if row["codec_type"] == stream_kind]
        if stream_index.isdigit():
            index = int(stream_index)
            rows = rows[index:index + 1]
    fields = entries_from_option(option_value(args, "-show_entries"))
    if not fields:
        fields = ["codec_type", "width", "height", "avg_frame_rate", "r_frame_rate", "sample_rate"]
    rows = [{field: row.get(field) for field in fields} for row in rows]
    output = option_value(args, "-of") or "default"
    if output.startswith("json"):
        print(json.dumps({"streams": rows}, ensure_ascii=False))
    elif output.startswith("csv"):
        for row in rows:
            print(",".join("" if row.get(field) is None else str(row[field]) for field in fields))
    else:
        for row in rows:
            for field in fields:
                value = row.get(field)
                if value is not None:
                    print(f"{field}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
