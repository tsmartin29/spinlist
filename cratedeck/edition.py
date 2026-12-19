"""Edition info for the open-source build.

SpinList is free software (GPL-3.0). There is no licence key, no activation, no revoked-keys list and no export limit.
The app still checks the signed update feed (see updater.py); that check has nothing to do with licensing.
"""
import json
import pathlib

RES = pathlib.Path(__file__).parent / "resources"


def config():
    try:
        return json.loads((RES / "app_config.json").read_text())
    except Exception:
        return {}


def status():
    cfg = config()
    return dict(licensed=False, free=True, plan="free", limit=None, product=cfg.get("product_name", "SpinList"),
                support=cfg.get("support_email", ""))
