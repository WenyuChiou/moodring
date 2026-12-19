import hashlib
import json
from datetime import date, timedelta

import pytest

from src import stoxx_prices


def test_issuer_eod_extends_the_sealed_chart_without_replacing_matching_history(tmp_path, monkeypatch):
    start = date(2026, 9, 1)
    days = [start + timedelta(days=i) for i in range(50)]
    rows = [{"session_date": day.isoformat(), "adjusted_close": 5010.123} for day in days[:49]]
    raw = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    receipt = {"url": stoxx_prices.CHART_URL, "sha256": "f" * 64, "received_at": "2026-11-01T01:00:00+00:00"}
    payload = {"rows": rows, "rows_sha256": hashlib.sha256(raw).hexdigest(), "chart_receipt": receipt}
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps(payload), encoding="utf-8")

    class Report:
        url = stoxx_prices.EOD_URL
        content = ("Date;Symbol;Indexvalue;\n" + "".join(f"{day:%d.%m.%Y};SX5E;5010.12;\n" for day in days)).encode()

        def raise_for_status(self):
            return None

    def fetch(url, timeout):
        assert url == stoxx_prices.EOD_URL and timeout == 14
        return Report()

    monkeypatch.setattr(stoxx_prices.requests, "get", fetch)
    prices, receipts = stoxx_prices.fetch_daily(14, seed=seed)
    assert prices[days[0]] == 5010.123
    assert prices[days[-1]] == 5010.12
    assert receipts[0] == receipt and receipts[1]["sha256"] == hashlib.sha256(Report.content).hexdigest()

    base = {"provider": "STOXX", "provider_receipts": receipts,
            "price_window": {"ticker": "SX5E", "auto_adjust": False, "rows": rows}}
    assert stoxx_prices.fetch_daily(14, base_source=base)[0] == prices
    Report.content = Report.content.replace(b"5010.12", b"5010.13")
    with pytest.raises(ValueError, match="end-of-day close disagree"):
        stoxx_prices.fetch_daily(14, base_source=base)
    payload["rows_sha256"] = "f" * 64
    seed.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="checksum mismatch"):
        stoxx_prices.fetch_daily(14, seed=seed)
