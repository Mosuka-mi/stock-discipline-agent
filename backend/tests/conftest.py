import sys
from pathlib import Path

# backend/ 是导入根（工具里写的是 `from tools import ...`）
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
