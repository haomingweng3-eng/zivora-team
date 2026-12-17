"""Bootstrap for an isolated run_python child. Executed before the user's script."""
import os
import runpy
import sys
from pathlib import Path


def setup_fonts():
    import matplotlib
    from matplotlib import font_manager

    matplotlib.use("Agg")
    families = ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Noto Sans CJK JP",
                "Source Han Sans SC", "WenQuanYi Zen Hei", "SimSun", "Droid Sans Fallback")
    installed = {font.name: font.fname for font in font_manager.fontManager.ttflist}
    for name in [*families, *sorted(installed)]:
        if name not in installed:
            continue
        try:
            from matplotlib.ft2font import FT2Font
            font = FT2Font(installed[name])
            if all(font.get_char_index(ord(ch)) for ch in "中文图表"):
                matplotlib.rcParams["font.sans-serif"] = [name, "DejaVu Sans"]
                matplotlib.rcParams["font.family"] = "sans-serif"
                matplotlib.rcParams["axes.unicode_minus"] = False
                os.environ["GROKBOT_CJK_FONT"] = installed[name]
                return
        except (OSError, RuntimeError):
            continue
    print("未找到中文字体，请安装 Noto Sans CJK 或微软雅黑。", file=sys.stderr)


if __name__ == "__main__":
    import grokbot_sdk as gb
    # Use UTF-8 for CSV/text and UTF-8-capable XML for openpyxl without monkey-patching codecs.
    os.environ["PYTHONUTF8"] = "1"
    target = Path(sys.argv[1])
    sys.argv = sys.argv[1:]
    sys.path[:1] = [str(Path.cwd()), os.environ["GROKBOT_WORKSPACE"]]
    try:
        setup_fonts()
    except ImportError:
        pass
    if "pandas" in target.read_text(encoding="utf8"):
        try:
            import pandas
            pandas.set_option("display.encoding", "utf-8")
            pandas.set_option("display.unicode.east_asian_width", True)
        except ImportError:
            pass
    runpy.run_path(str(target), init_globals={"gb":gb}, run_name="__main__")
