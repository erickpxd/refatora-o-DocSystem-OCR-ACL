"""CLI de inspeção rápida do estado dos Feature Toggles (Frontend SPA & Backend Gateway)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from prototype.toggles.client import FeatureFlagClient  # noqa: E402
from prototype.toggles.frontend_toggle import FrontendFeatureToggleController  # noqa: E402


def main() -> None:
    client = FeatureFlagClient()
    ctrl = FrontendFeatureToggleController(client)
    print("=== [1] ESTADO INICIAL (MODERN FLOW) ===")
    print(json.dumps(ctrl.get_ui_state(user_id="sunamita.santana"), indent=2, ensure_ascii=False))

    client.set_override("ff_ocr_microservice", False, reason="emergency_rollback")
    client.set_override("ff_search_microservice", False, reason="emergency_rollback")
    client.set_override("ff_view_microservice", False, reason="emergency_rollback")
    print("\n=== [2] ESTADO APÓS ROLLBACK (LEGACY FLOW) ===")
    print(json.dumps(ctrl.get_ui_state(user_id="sunamita.santana"), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
