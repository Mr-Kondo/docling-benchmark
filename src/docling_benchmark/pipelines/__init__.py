"""解析の方式。方式の追加は、Method を実装してここに登録する。"""


def create(name: str, config: dict):
    """名前の方式を作る。モデルの読込は load() で行う（ここでは ML ライブラリを読み込まない）。"""
    if name == "docling":
        from .docling_standard import DoclingStandard

        return DoclingStandard(config)
    if name == "granite_v2":
        from .granite_v2 import GraniteV2

        return GraniteV2(config)
    if name == "hybrid":
        from .hybrid import Hybrid

        return Hybrid(config)
    raise ValueError(f"未知の方式です: {name}")
