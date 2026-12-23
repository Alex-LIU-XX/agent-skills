#!/usr/bin/env python3
"""extract_figures.py — 从论文 PDF / arXiv 源图中提取可嵌入笔记的图片。

支持三种输入：
  --pdf <paper.pdf>       论文 PDF 的某一页（默认整页，可裁剪页面区域）
  --figure <fig.pdf|svg>  单独的图文件（arXiv 源包 figs/ 下常见）；
  --image <fig.png|jpg>   单独的位图（可等比缩小）。

用法：
  python3 extract_figures.py --pdf paper.pdf --page 7 --out fig3.png
  python3 extract_figures.py --pdf paper.pdf --page 7 \
      --crop-frac 0.05,0.55,0.95,0.95 --out fig3.png
  python3 extract_figures.py --figure figs/tokenizer_v2.pdf --out fig3.png \
      --dpi 200 --max-width 1600
  python3 extract_figures.py --image figs/teaser.png --out fig1.png --max-width 1400

依赖：
  - 渲染 PDF 优先用 PyMuPDF（import pymupdf 或 fitz）；没有时退回 pdftoppm。
  - --image / --max-width 的缩放优先用 Pillow；没有时退回 PyMuPDF，最后才直接复制。
  - 只用 Python 标准库发命令；第三方库都是环境里可选的 PDF/图像工具。

质量检查：
  - 渲染后检查图片是否几乎全白（坏页、空图、选错页），默认报错；确需保留用 --allow-blank。
  - 输出前打印尺寸、非白像素比例与文件大小；建议提取后打开看一眼再嵌入笔记。

退出码：0 成功；1 图片为空/渲染失败；2 参数或依赖错误。
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MIN_NONWHITE = 0.001  # 低于 0.1% 非白像素视为空白图


def parse_pair_list(raw: str, name: str) -> tuple[float, float, float, float]:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        raise ValueError(f"{name} 需要 4 个逗号分隔的数：x0,y0,x1,y1")
    try:
        values = [float(p) for p in parts]
    except ValueError as exc:
        raise ValueError(f"{name} 含非数字：{raw!r}") from exc
    x0, y0, x1, y1 = values
    if not (x0 < x1 and y0 < y1):
        raise ValueError(f"{name} 需满足 x0<x1 且 y0<y1：{raw!r}")
    return x0, y0, x1, y1


def load_pymupdf():
    try:
        import pymupdf  # type: ignore

        return pymupdf
    except ImportError:
        try:
            import fitz  # type: ignore

            return fitz
        except ImportError:
            return None


def clip_rect(module, page, crop_points, crop_frac):
    rect = page.rect
    if crop_frac:
        x0, y0, x1, y1 = crop_frac
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            raise ValueError("--crop-frac 需在 0–1 之间，且 x0<x1、y0<y1")
        return module.Rect(
            rect.x0 + x0 * rect.width,
            rect.y0 + y0 * rect.height,
            rect.x0 + x1 * rect.width,
            rect.y0 + y1 * rect.height,
        )
    if crop_points:
        x0, y0, x1, y1 = crop_points
        clip = module.Rect(x0, y0, x1, y1)
        if not clip.intersects(rect):
            raise ValueError("--crop 与页面区域没有交集")
        return clip
    return None


def render_with_pymupdf(module, source: Path, page_no: int, dpi: int, clip):
    doc = module.open(str(source))
    if doc.page_count < 1:
        raise RuntimeError(f"文件没有页面：{source}")
    if page_no < 1 or page_no > doc.page_count:
        raise RuntimeError(f"页码 {page_no} 超出范围（1–{doc.page_count}）")
    page = doc[page_no - 1]
    rect = clip_rect(module, page, clip[0], clip[1]) if clip else None
    return page.get_pixmap(dpi=dpi, clip=rect, alpha=False)


def render_with_pdftoppm(source: Path, page_no: int, dpi: int, out: Path) -> None:
    exe = shutil.which("pdftoppm")
    if not exe:
        print(
            "错误：Python 里没有 PyMuPDF，系统里也没有 pdftoppm；无法渲染 PDF。",
            file=sys.stderr,
        )
        raise SystemExit(2)
    with tempfile.TemporaryDirectory() as tmp:
        prefix = Path(tmp) / "page"
        cmd = [
            exe,
            "-f",
            str(page_no),
            "-l",
            str(page_no),
            "-r",
            str(dpi),
            "-png",
            "-singlefile",
            str(source),
            str(prefix),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0 or not (prefix.with_suffix(".png")).exists():
            raise RuntimeError(
                "pdftoppm 渲染失败："
                + (proc.stderr.strip() or proc.stdout.strip() or "未知错误")
            )
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(prefix.with_suffix(".png"), out)


def nonwhite_fraction(module, path: Path):
    try:
        doc = module.open(str(path))
        pix = doc[0].get_pixmap(dpi=30, colorspace=module.csGRAY)
    except Exception:
        return None
    samples = pix.samples
    if not samples:
        return None
    nonwhite = sum(1 for value in samples if value < 245)
    return nonwhite / len(samples)


def resize_with_pillow(path: Path, max_width: int) -> tuple[int, int] | None:
    try:
        from PIL import Image  # type: ignore
    except ImportError:
        return None
    with Image.open(path) as image:
        if image.width <= max_width:
            return image.width, image.height
        ratio = max_width / image.width
        new_size = (max_width, max(1, round(image.height * ratio)))
        resized = image.resize(new_size, Image.LANCZOS)
        if path.suffix.lower() in (".jpg", ".jpeg") and resized.mode not in ("RGB", "L"):
            resized = resized.convert("RGB")
        resized.save(path)
        return resized.width, resized.height


def resize_with_pymupdf(module, path: Path, max_width: int) -> tuple[int, int] | None:
    try:
        doc = module.open(str(path))
        pix = doc[0].get_pixmap(dpi=200)
    except Exception:
        return None
    if pix.width <= max_width:
        return pix.width, pix.height
    ratio = max_width / pix.width
    new_dpi = max(1, int(round(200 * ratio)))
    pix = doc[0].get_pixmap(dpi=new_dpi)
    pix.save(str(path))
    return pix.width, pix.height


def copy_or_convert_image(module, source: Path, out: Path, max_width: int | None) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() == out.suffix.lower() and not max_width:
        shutil.copyfile(source, out)
        return

    try:
        from PIL import Image  # type: ignore

        with Image.open(source) as image:
            converted = image.copy()
        if max_width and converted.width > max_width:
            ratio = max_width / converted.width
            converted = converted.resize(
                (max_width, max(1, round(converted.height * ratio))),
                Image.LANCZOS,
            )
        if out.suffix.lower() in (".jpg", ".jpeg") and converted.mode not in ("RGB", "L"):
            converted = converted.convert("RGB")
        converted.save(out)
        return
    except ImportError:
        pass

    if module is not None:
        doc = module.open(str(source))
        pix = doc[0].get_pixmap(dpi=200)
        if max_width and pix.width > max_width:
            ratio = max_width / pix.width
            pix = doc[0].get_pixmap(dpi=max(1, int(round(200 * ratio))))
        pix.save(str(out))
        return

    if source.suffix.lower() == out.suffix.lower():
        shutil.copyfile(source, out)
        return
    raise RuntimeError("需要 Pillow 或 PyMuPDF 才能转换图片格式")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="从论文 PDF / 单独图文件提取可嵌入 Markdown 笔记的图片。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python3 extract_figures.py --pdf paper.pdf --page 4 --out fig2.png\n"
            "  python3 extract_figures.py --pdf paper.pdf --page 7 "
            "--crop-frac 0.05,0.55,0.95,0.95 --out fig3.png\n"
            "  python3 extract_figures.py --figure figs/tokenizer_v2.pdf --out fig3.png\n"
            "  python3 extract_figures.py --image figs/teaser.png --out fig1.png --max-width 1400"
        ),
    )
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--pdf", help="论文 PDF 路径")
    source_group.add_argument("--figure", help="单独的图文件（PDF/SVG/位图）")
    source_group.add_argument("--image", help="单独的位图（PNG/JPG）")
    parser.add_argument("--page", type=int, default=1, help="页码，从 1 开始（默认 1）")
    parser.add_argument(
        "--out", required=True, help="输出图片路径（.png/.jpg/.webp）"
    )
    parser.add_argument("--dpi", type=int, default=200, help="渲染 DPI（默认 200）")
    parser.add_argument(
        "--crop",
        help="按 PDF 坐标裁剪：x0,y0,x1,y1（单位 pt）",
    )
    parser.add_argument(
        "--crop-frac",
        help="按页面比例裁剪：x0,y0,x1,y1（0–1，便于先看整页再定区域）",
    )
    parser.add_argument(
        "--max-width",
        type=int,
        default=None,
        help="输出最大宽度（像素），按比例缩小，便于嵌入笔记",
    )
    parser.add_argument(
        "--allow-blank",
        action="store_true",
        help="即使渲染结果几乎全白也保留（默认报错，防止坏页/空图）",
    )
    args = parser.parse_args(argv)

    if args.dpi <= 0:
        print("错误：--dpi 必须大于 0", file=sys.stderr)
        return 2
    if args.max_width is not None and args.max_width <= 0:
        print("错误：--max-width 必须大于 0", file=sys.stderr)
        return 2

    out = Path(args.out)
    if out.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        print("错误：--out 请使用 .png / .jpg / .jpeg / .webp", file=sys.stderr)
        return 2

    module = load_pymupdf()
    try:
        if args.pdf or args.figure:
            source = Path(args.pdf or args.figure)
            if not source.exists():
                print(f"错误：文件不存在：{source}", file=sys.stderr)
                return 2
            if args.crop and args.crop_frac:
                raise ValueError("--crop 与 --crop-frac 只能选一个")
            crop_points = parse_pair_list(args.crop, "--crop") if args.crop else None
            crop_frac = (
                parse_pair_list(args.crop_frac, "--crop-frac") if args.crop_frac else None
            )
            if module is not None:
                pix = render_with_pymupdf(
                    module,
                    source,
                    args.page,
                    args.dpi,
                    (crop_points, crop_frac),
                )
                out.parent.mkdir(parents=True, exist_ok=True)
                pix.save(str(out))
            else:
                if crop_points or crop_frac:
                    print(
                        "错误：没有 PyMuPDF 时无法裁剪，请先安装 pymupdf 或整页渲染后再裁。",
                        file=sys.stderr,
                    )
                    return 2
                render_with_pdftoppm(source, args.page, args.dpi, out)
        else:
            source = Path(args.image)
            if not source.exists():
                print(f"错误：文件不存在：{source}", file=sys.stderr)
                return 2
            if args.crop or args.crop_frac:
                print("错误：--crop/--crop-frac 只适用于 PDF/图 PDF。", file=sys.stderr)
                return 2
            copy_or_convert_image(module, source, out, args.max_width)

        if args.max_width:
            resized = resize_with_pillow(out, args.max_width)
            if resized is None and module is not None:
                resized = resize_with_pymupdf(module, out, args.max_width)
            if resized is None:
                print("警告：没有 Pillow/PyMuPDF，未能按 --max-width 缩小。", file=sys.stderr)
    except SystemExit:
        raise
    except Exception as exc:
        print(f"错误：提取图片失败：{exc}", file=sys.stderr)
        return 1

    if not out.exists():
        print(f"错误：输出文件没有生成：{out}", file=sys.stderr)
        return 1

    fraction = nonwhite_fraction(module, out) if module is not None else None
    if fraction is not None and fraction < MIN_NONWHITE and not args.allow_blank:
        print(
            f"错误：输出几乎全白（非白像素 {fraction:.4%}），可能是空页、坏图或裁剪区域错了：{out}\n"
            "      检查页码/裁剪区域；确需保留请加 --allow-blank。",
            file=sys.stderr,
        )
        return 1

    if module is not None:
        try:
            pix = module.Pixmap(str(out))
            width, height = pix.width, pix.height
        except Exception:
            width = height = None
    else:
        width = height = None
    size_text = f"{width:.0f}x{height:.0f}" if width and height else "未知尺寸"
    fraction_text = f"{fraction:.1%}" if fraction is not None else "未检查"
    print(f"saved: {out}")
    print(f"size: {size_text} px | non-white: {fraction_text} | bytes: {out.stat().st_size}")
    if fraction is not None and fraction < 0.005:
        print(
            "提示：非白像素很少，请打开确认是不是只有一条线/误裁了空白区域。",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
