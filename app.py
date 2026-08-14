#!/usr/bin/env python3
"""
High-Quality Image → ASCII Art Converter
- Dense ASCII matching TikTok-style portraits
- High-res PNG + PDF (print-perfect, no quality loss)
- Optional typing-animation video
"""

import os
import io
import math
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageEnhance
import gradio as gr
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

# Optional video support
try:
    from moviepy import ImageSequenceClip
    HAS_MOVIEPY = True
except ImportError:
    HAS_MOVIEPY = False

# ----------------- Config -----------------
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
FONT_PATH_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"

# Character sets (dark → light)
CHARSETS = {
    "Standard Dense": "@%#*+=-:. ",
    "Classic Detailed": "$@B%8&WM#*oahkbdpqwmZO0QLCJUYXzcvunxrjft/\\|()1{}[]?-_+~<>i!lI;:,\"^`'. ",
    "Numbers Heavy (TikTok style)": "#############333333333?????????:::::::::........          ",
    "Blocks": "\u2588\u2593\u2592\u2591 ",
    "Minimal": "@#*+=-:. ",
    "Binary-ish": "#0O1Il;:\u00b7. ",
}

# Register font for PDF
pdfmetrics.registerFont(TTFont("DejaVuMono", FONT_PATH))
pdfmetrics.registerFont(TTFont("DejaVuMono-Bold", FONT_PATH_BOLD))


def load_and_preprocess(img: Image.Image, invert: bool, brightness: float, contrast: float) -> Image.Image:
    """Convert to grayscale and apply adjustments."""
    if img.mode != "L":
        img = img.convert("L")
    if invert:
        img = ImageOps.invert(img)
    if brightness != 1.0:
        img = ImageEnhance.Brightness(img).enhance(brightness)
    if contrast != 1.0:
        img = ImageEnhance.Contrast(img).enhance(contrast)
    return img


def image_to_ascii_array(img: Image.Image, cols: int, charset: str) -> list[str]:
    """
    Convert grayscale image to list of ASCII lines.
    Uses high-quality area sampling.
    """
    chars = list(charset)
    n_chars = len(chars)

    # Maintain aspect ratio (characters are taller than wide ~ 0.55)
    w, h = img.size
    aspect = h / w
    rows = max(1, int(cols * aspect * 0.55))

    # High-quality resize
    img_small = img.resize((cols, rows), Image.Resampling.LANCZOS)
    pixels = np.array(img_small, dtype=np.float32) / 255.0

    lines = []
    for y in range(rows):
        line = ""
        for x in range(cols):
            # Map 0 (dark) → dense char, 1 (light) → light char
            idx = min(n_chars - 1, int(pixels[y, x] * n_chars))
            line += chars[idx]
        lines.append(line)
    return lines


def render_ascii_to_image(
    lines: list[str],
    font_size: int = 14,
    bg_color: tuple = (0, 0, 0),
    fg_color: tuple = (255, 255, 255),
    padding: int = 20,
    bold: bool = False,
) -> Image.Image:
    """Render ASCII lines into a high-resolution PIL Image."""
    font = ImageFont.truetype(FONT_PATH_BOLD if bold else FONT_PATH, font_size)

    # Measure character size accurately
    dummy = Image.new("RGB", (10, 10))
    draw = ImageDraw.Draw(dummy)
    bbox = draw.textbbox((0, 0), "M", font=font)
    char_w = bbox[2] - bbox[0]
    char_h = bbox[3] - bbox[1] + 2  # small extra for line spacing

    cols = max(len(line) for line in lines) if lines else 1
    rows = len(lines)

    img_w = cols * char_w + 2 * padding
    img_h = rows * char_h + 2 * padding

    img = Image.new("RGB", (img_w, img_h), bg_color)
    draw = ImageDraw.Draw(img)

    y = padding
    for line in lines:
        draw.text((padding, y), line, font=font, fill=fg_color)
        y += char_h

    return img


def create_pdf(lines: list[str], output_path: str, title: str = "ASCII Art"):
    """Create a print-ready PDF with true vector text (infinite quality)."""
    # Estimate page size needed
    font_size = 6  # points – small so dense art fits
    cols = max(len(l) for l in lines) if lines else 80
    rows = len(lines)

    # Approximate width/height in points (1 pt ≈ 0.35 mm)
    # DejaVu Mono is roughly 0.6 * font_size wide
    page_w = cols * font_size * 0.6 + 40
    page_h = rows * font_size * 1.15 + 60

    # Cap to reasonable print sizes, scale font if needed
    max_w, max_h = 2000, 2800  # points (~ A1-ish)
    scale = min(1.0, max_w / page_w, max_h / page_h)
    font_size *= scale
    page_w *= scale
    page_h *= scale

    c = canvas.Canvas(output_path, pagesize=(page_w, page_h))
    c.setFont("DejaVuMono", font_size)

    # Title
    c.setFont("DejaVuMono-Bold", 10)
    c.drawString(20, page_h - 25, title)
    c.setFont("DejaVuMono", font_size)

    y = page_h - 45
    line_height = font_size * 1.15
    for line in lines:
        c.drawString(20, y, line)
        y -= line_height
        if y < 20:
            break  # safety

    c.save()


def create_typing_video(
    lines: list[str],
    output_path: str,
    font_size: int = 12,
    fps: int = 15,
    chars_per_frame: int = 8,
    bg_color: tuple = (0, 0, 0),
    fg_color: tuple = (220, 220, 220),
    duration_hold: float = 2.0,
):
    """
    Create a typing-animation video that reveals the ASCII art progressively.
    Similar vibe to the TikTok (characters appearing).
    """
    if not HAS_MOVIEPY:
        raise RuntimeError("moviepy not available")

    full_text = "\n".join(lines)
    total_chars = len(full_text)

    # Pre-render the final image size
    final_img = render_ascii_to_image(lines, font_size=font_size, bg_color=bg_color, fg_color=fg_color)
    w, h = final_img.size

    frames = []
    revealed = 0

    # Progressive reveal
    while revealed < total_chars:
        revealed = min(total_chars, revealed + chars_per_frame)
        # Build partial text
        partial = full_text[:revealed]
        # Add blinking cursor
        if revealed < total_chars and (revealed // chars_per_frame) % 2 == 0:
            partial += "\u258c"

        partial_lines = partial.split("\n")
        # Pad to same number of lines so layout is stable
        while len(partial_lines) < len(lines):
            partial_lines.append("")

        frame = render_ascii_to_image(
            partial_lines[: len(lines)],
            font_size=font_size,
            bg_color=bg_color,
            fg_color=fg_color,
        )
        # Ensure exact size
        if frame.size != (w, h):
            frame = frame.resize((w, h), Image.Resampling.NEAREST)
        frames.append(np.array(frame))

    # Hold the final frame
    final_arr = np.array(final_img)
    hold_frames = int(fps * duration_hold)
    frames.extend([final_arr] * hold_frames)

    clip = ImageSequenceClip(frames, fps=fps)
    clip.write_videofile(
        output_path,
        codec="libx264",
        audio=False,
        preset="medium",
        ffmpeg_params=["-crf", "18"],  # high quality
        logger=None,
    )
    clip.close()


def process(
    image: Image.Image,
    cols: int,
    charset_name: str,
    invert: bool,
    brightness: float,
    contrast: float,
    make_video: bool,
    font_size_png: int,
    chars_per_frame: int,
):
    if image is None:
        raise gr.Error("Please upload an image first.")

    charset = CHARSETS[charset_name]
    img = load_and_preprocess(image, invert, brightness, contrast)
    lines = image_to_ascii_array(img, cols, charset)

    # --- High-res PNG ---
    png_img = render_ascii_to_image(
        lines,
        font_size=font_size_png,
        bg_color=(0, 0, 0),
        fg_color=(255, 255, 255),
        bold=True,
    )

    # Save to temp files
    tmpdir = tempfile.mkdtemp()
    png_path = os.path.join(tmpdir, "ascii_art_highres.png")
    pdf_path = os.path.join(tmpdir, "ascii_art_print.pdf")
    txt_path = os.path.join(tmpdir, "ascii_art.txt")
    video_path = os.path.join(tmpdir, "ascii_typing.mp4")

    png_img.save(png_path, "PNG", optimize=True)

    # PDF (vector – perfect for printing at any size)
    create_pdf(lines, pdf_path, title="High-Quality ASCII Art")

    # TXT
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    video_out = None
    if make_video and HAS_MOVIEPY:
        try:
            create_typing_video(
                lines,
                video_path,
                font_size=max(8, font_size_png - 4),
                fps=12,
                chars_per_frame=chars_per_frame,
            )
            video_out = video_path
        except Exception as e:
            print("Video generation failed:", e)
            video_out = None

    # Also return a smaller preview version
    preview = png_img.copy()
    preview.thumbnail((900, 1200), Image.Resampling.LANCZOS)

    return (
        preview,
        png_path,
        pdf_path,
        txt_path,
        video_out,
        f"Generated {len(lines)} lines \u00d7 {cols} chars\nPNG size: {png_img.size[0]}\u00d7{png_img.size[1]} px",
    )


# ----------------- Gradio UI -----------------
with gr.Blocks(title="High-Quality ASCII Art Studio") as demo:
    gr.Markdown(
        """
        <div class="main-title">\ud83d\udd24 High-Quality ASCII Art Studio</div>
        <div class="subtitle">
        Upload any photo \u2192 dense TikTok-style ASCII \u2192 download print-ready PNG + PDF (zero quality loss) + optional typing video
        </div>
        """
    )

    with gr.Row():
        with gr.Column(scale=1):
            image_in = gr.Image(type="pil", label="Upload any picture", height=320)
            
            cols = gr.Slider(60, 350, value=160, step=10, label="ASCII Width (characters) \u2014 higher = more detail")
            charset = gr.Dropdown(
                list(CHARSETS.keys()),
                value="Numbers Heavy (TikTok style)",
                label="Character Set",
            )
            with gr.Row():
                invert = gr.Checkbox(False, label="Invert (light background subject)")
                make_video = gr.Checkbox(True, label="Create typing-animation video")
            
            brightness = gr.Slider(0.4, 2.0, value=1.1, step=0.05, label="Brightness")
            contrast = gr.Slider(0.5, 2.5, value=1.3, step=0.05, label="Contrast")
            font_size = gr.Slider(8, 22, value=14, step=1, label="PNG Font Size (higher = larger file & sharper print)")
            chars_per_frame = gr.Slider(3, 40, value=12, step=1, label="Typing speed (chars per video frame)")

            btn = gr.Button("\u2728 Generate High-Quality ASCII", variant="primary", size="lg")

        with gr.Column(scale=1):
            preview = gr.Image(label="Preview", height=420)
            status = gr.Textbox(label="Status", interactive=False)
            
            gr.Markdown("### Downloads (print-ready)")
            with gr.Row():
                png_file = gr.File(label="High-Res PNG")
                pdf_file = gr.File(label="Print PDF (vector)")
            with gr.Row():
                txt_file = gr.File(label="Raw ASCII (.txt)")
                video_file = gr.File(label="Typing Video (MP4)")

    btn.click(
        fn=process,
        inputs=[image_in, cols, charset, invert, brightness, contrast, make_video, font_size, chars_per_frame],
        outputs=[preview, png_file, pdf_file, txt_file, video_file, status],
    )

    gr.Markdown(
        """
        ---
        **Tips for best results (matching the TikTok style)**
        - Use **Numbers Heavy (TikTok style)** charset + good contrast.
        - For portraits: width 140\u2013220 usually looks excellent.
        - The **PDF** is pure vector text \u2192 you can print it at any size (A4, A3, poster) with zero quality loss.
        - The PNG is already high-resolution; increase \u201cPNG Font Size\u201d if you need even larger prints.
        - Video uses a clean black background + progressive reveal (typing effect).
        """
    )

if __name__ == "__main__":
    demo.launch(
        server_name="0.0.0.0",
        server_port=7860,
        share=True,          # Creates a public link you can open on your phone
        theme=gr.themes.Soft(primary_hue="violet"),
        css="""
        .main-title {text-align: center; font-size: 1.8em; margin-bottom: 0.2em;}
        .subtitle {text-align: center; color: #888; margin-bottom: 1.5em;}
        """,
    )
