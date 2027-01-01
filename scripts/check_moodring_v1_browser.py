"""Exercise local MoodRing without publishing. Requires Playwright and its browsers."""
import argparse
import csv
import io
import json
import re
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def download(page, selector):
    with page.expect_download() as event:
        page.locator(selector).click()
    return event.value.path().read_bytes()


def check_mix(page, mobile):
    score = page.locator("#score").inner_text()
    action = page.locator("#mix")
    action.tap() if mobile else action.press("Enter")
    expect(action).to_have_attribute("aria-expanded", "true")
    expect(page.locator("#similar-panel")).to_be_hidden()
    expect(page.locator("#blind-panel")).to_be_hidden()
    estimate = page.locator("#mix-value")
    expect(estimate).to_have_text("15.49%")
    expect(page.locator("#mix-independent")).to_have_text("8.94%")
    slider = page.locator("#mix-correlation")
    slider.press("Home")
    expect(estimate).to_have_text("8.94%")
    n = page.locator("#mix-count button[value='9']")
    n.tap() if mobile else n.click()
    expect(n).to_have_attribute("aria-pressed", "true")
    expect(estimate).to_have_text("6.67%")
    slider.press("End")
    expect(estimate).to_have_text("20.00%")
    page.locator("#mix-evidence summary").click()
    for expected in ("4,439 / 4,681", "94.83%", "951 / 1,518", "62.65%"):
        expect(page.locator("#mix-evidence")).to_contain_text(expected)
    weights = page.locator("#mix-weights")
    summary = weights.locator("summary")
    expect(summary).to_be_visible()
    table = weights.locator("table")
    expect(table).to_be_hidden()
    summary.tap() if mobile else summary.press("Space")
    expect(table).to_be_visible()
    expect(weights).to_contain_text("4,508")
    fee = weights.locator("#mix-fee")
    expect(fee).to_be_visible()
    expect(fee).to_have_accessible_name(re.compile("單邊費率|Fee per side"))
    expect(fee).to_have_value("15")
    expect(weights.locator("a")).to_have_attribute("href", re.compile(r"/reports/etf-risk-share\.md$"))
    expect(table.locator("th[scope=row]")).to_have_count(6)
    buttons = weights.locator("button")
    expect(buttons).to_have_count(3)
    adjusted = ["25.7%", "26.0%", "17.49%", "4.50%", "7.91%", "0.680%"]
    pairs = [
        (["28.0%", "20.0%", "18.16%", "4.68%", "3.01%", "0.691%"], adjusted),
        (["29.1%", "30.7%", "17.52%", "4.49%", "2.88%", "0.712%"], adjusted),
        (["7.91%", "25.7%", "26.0%", "17.49%", "4.50%", "0.680%"],
         ["3.70%", "25.8%", "25.9%", "17.51%", "4.51%", "0.686%"]),
    ]
    for index, (left, right) in enumerate(pairs):
        choice = buttons.nth(index)
        if index:
            choice.tap() if mobile else choice.press("Enter")
        expect(choice).to_have_attribute("aria-pressed", "true")
        expect(weights.locator('button[aria-pressed=false]')).to_have_count(2)
        expect(table.locator("td:first-child")).to_have_text(left)
        expect(table.locator("td:last-child")).to_have_text(right)
    expect(weights).to_contain_text("0.63")
    for rate, returns in (("0", ["0.692%", "0.691%"]), ("30", ["0.668%", "0.680%"])):
        fee.select_option(rate)
        expect(table.locator("tbody tr:last-child td")).to_have_text(returns)
    expect(weights).to_contain_text("1.26")
    buttons.first.click()
    expect(fee).to_have_value("30")
    expect(table.locator("tbody tr:last-child td")).to_have_text(["0.687%", "0.668%"])
    fee.select_option("15")
    expect(table.locator("td:first-child")).to_have_text(pairs[0][0])
    expect(estimate).to_have_text("20.00%")
    expect(page.locator("#score")).to_have_text(score)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    action.click()
    expect(page.locator("#mix-panel")).to_be_hidden()


def exercise_taiex_cursor(page, site, evidence, *, mobile, engine):
    pointer = json.loads((site / "data/current.json").read_bytes())
    release = (site / "data" / pointer["dashboard"]).parent
    timeline = json.loads((release / "v1.json").read_bytes())["trends"]["tw"]["rows"]
    chart, select = page.locator("#trend"), page.locator("#history-date")
    tooltip = page.locator("#history-tooltip")
    expect(page.locator("#trend-periods")).to_be_visible()
    expect(tooltip).to_be_hidden()
    dates = select.locator("option").evaluate_all("(options) => options.map(option => option.value)")
    mature = next(row for row in reversed(timeline)
                  if row["forward_20d_status"] == "realized" and row["date"] in dates
                  and abs(row["forward_20d_pct"]) >= 0.1)
    chart.evaluate("(element) => window.scrollBy(0, element.getBoundingClientRect().top - 100)")
    bounds = chart.bounding_box()

    def point_at(day):
        current = chart.bounding_box()
        x = 29 + (current["width"] - 84) * dates.index(day) / (len(dates) - 1)
        if mobile:
            # WebKit truncates fractional tap coordinates. At one pixel per
            # session, target the nearest pixel so the intended date is hit.
            chart.tap(position=dict(x=round(x), y=150))
        else:
            page.mouse.move(current["x"] + x, current["y"] + 150)
        expect(tooltip).to_have_attribute("data-date", day)
        expect(tooltip).to_be_visible()

    point_at(mature["date"])
    expect(tooltip).to_have_attribute("data-return-status", "realized")
    expect(page.locator("#history-tooltip-price")).to_have_text(f'{mature["taiex_close"]:,.2f}')
    expect(page.locator("#history-tooltip-return")).to_have_text(f'{mature["forward_20d_pct"]:+.2f}%')
    expect(page.locator("#history-crosshair")).to_be_visible()
    marker = page.locator("#history-crosshair").bounding_box()
    assert marker["y"] + marker["height"] < bounds["y"] + bounds["height"]
    card = tooltip.bounding_box()
    assert bounds["x"] <= card["x"] and card["x"] + card["width"] <= bounds["x"] + bounds["width"] + 1
    if not mobile:
        page.mouse.move(card["x"] + card["width"] / 2, card["y"] + card["height"] / 2)
        expect(tooltip).to_have_attribute("data-date", mature["date"])
    page.locator("#history-controls").screenshot(path=evidence / f"cursor-{engine}-{'mobile' if mobile else 'desktop'}.png")
    if not mobile:
        page.mouse.move(0, 0)
        expect(tooltip).to_be_hidden()
    point_at(dates[-1])
    expect(tooltip).to_have_attribute("data-return-status", "pending")
    expect(page.locator("#history-tooltip-return")).to_have_text(re.compile(r"未到期|Not yet due", re.I))
    if mobile:
        chart.tap(position=dict(x=chart.bounding_box()["width"] - 55, y=150))
        expect(tooltip).to_be_hidden()
    chart.focus()
    page.keyboard.press("Escape")
    expect(tooltip).to_be_hidden()
    if not mobile:
        page.mouse.move(bounds["x"] + 2, bounds["y"] - 5)
    select.select_option(dates[-2])
    expect(tooltip).to_have_attribute("data-date", dates[-2])
    expect(tooltip).to_be_visible()
    if not mobile:
        point_at(mature["date"])
        page.mouse.move(0, 0)
        expect(tooltip).to_have_attribute("data-date", dates[-2])
    if "2026-10-29" in dates:
        select.select_option("2026-10-29")
        expect(tooltip).to_have_attribute("data-score-status", "missing")
        expect(page.locator("#history-tooltip-score")).to_have_text("—")
        gap = next(row for row in timeline if row["date"] == "2026-10-29")
        expect(page.locator("#history-tooltip-return")).to_have_text(f'{gap["forward_20d_pct"]:+.2f}%')
        page.locator("#history-controls").screenshot(path=evidence / f"gap-{engine}-{'mobile' if mobile else 'desktop'}.png")
        if mobile:
            page.locator("#history-title").tap()
            expect(tooltip).to_be_hidden()
    archived = next((row for row in reversed(timeline)
                     if row["score_status"] == "archived" and row["date"] in dates), None)
    archive_key = page.locator('#trend-legend [data-style="archive"]')
    if archived:
        label = "舊檔" if mobile else "Archive"
        expect(archive_key).to_be_visible()
        expect(archive_key).to_have_text(label)
        select.select_option(archived["date"])
        expect(tooltip).to_have_attribute("data-score-status", "archived")
        expect(page.locator("#history-tooltip-score")).to_contain_text(label)
        expect(page.locator("#history-announced-date")).to_contain_text(label)
        expect(page.locator("#snapshot-detail")).to_contain_text("算法" if mobile else "formula")
        table_row = page.locator("#trend-data tr").filter(has_text=archived["date"])
        expect(table_row).to_contain_text(label)
    else:
        expect(archive_key).to_be_hidden()
    select.select_option(dates[-1])
    expect(page.locator("#history-tooltip-score")).not_to_contain_text(re.compile("舊檔|Archive"))
    page.keyboard.press("Escape")
    return mature["date"]


def check_hierarchy(page):
    expect(page.locator("#market-quote b")).to_be_visible()
    expect(page.locator("#trend-periods")).to_be_visible()
    assert page.evaluate("""() => {
        const size = selector => parseFloat(getComputedStyle(document.querySelector(selector)).fontSize);
        return size("#score") >= 3 * Math.max(size("#market-quote b"), size("#markets b"))
            && document.documentElement.scrollWidth <= innerWidth
            && document.querySelector("#trend").getBoundingClientRect().bottom <= innerHeight;
    }""")


def exercise_overview(page, *, mobile):
    """Protect the at-a-glance reading and verify the icon controls by action."""
    check_hierarchy(page)
    expect(page.locator("#indicators > div")).to_have_count(3)
    expect(page.locator("#indicators b")).to_have_text([
        re.compile(r"^\d+\.\d$"), re.compile(r"^\d+\.\d%$"), re.compile(r"^[+-]?\d+\.\d\d%$")
    ])
    for section in ("formula", "retail"):
        panel = page.locator(f"#{section}-details")
        expect(panel).not_to_have_attribute("open", "")
        control = panel.locator("summary")
        expect(control.locator("svg")).to_have_attribute("aria-hidden", "true")
        control.click()
        expect(panel.locator("#drivers" if section == "formula" else "#retail-brief")).to_be_visible()
        control.click()
    for selector in ("#quick-download", ".author", "#lang", "#history-prev", "#history-next"):
        action = page.locator(selector)
        expect(action).to_have_accessible_name(re.compile(r".+"))
        expect(action.locator("svg")).to_have_attribute("aria-hidden", "true")
        rect = action.bounding_box()
        assert min(rect["width"], rect["height"]) >= 44, (selector, rect)
    button = page.locator("#quick-download")
    button.tap() if mobile else button.press("Enter")
    expect(page.locator("#downloads-title")).to_be_focused()
    expect(page.locator("#range-start")).to_be_visible()
    page.locator("#downloads-title").click()
    page.locator(".author").click()
    expect(page.locator("#researcher")).to_be_in_viewport()
    for _ in range(2):
        lang = page.locator("#lang")
        lang.tap() if mobile else lang.click()
        expect(page.locator("#market-quote b")).to_be_visible()
        expect(page.locator("#ticker")).to_be_visible()
        expect(page.locator("#markets [aria-current]")).to_have_attribute("data-market", "tw")
    expect(page.locator("html")).to_have_attribute("lang", "zh-Hant" if mobile else "en")


def check_risk_freshness(page, base, language, market_records, health, research, version):
    current = research.get("volatility", {}).get("us", {}).get("current", {})
    if current.get("status") != "estimated":
        return
    due = page.evaluate("new Date(Date.now()+3600000).toISOString()")
    record = dict(market_records["us"], next_due_at=due, status="verified")
    dashboard = dict(version=version, markets=dict(market_records, us=record))
    market = dict(health["us"], status="verified")
    checks = dict(version=version, markets=dict(health, us=market))
    page.route("**/dashboard.json", lambda route: route.fulfill(json=dashboard))
    page.route("**/market-health.json", lambda route: route.fulfill(json=checks))
    try:
        now = page.evaluate("new Date(Date.now()-60000).toISOString()")
        old = page.evaluate("new Date(Date.now()-7*3600000).toISOString()")
        for index, stamp in enumerate((now, None, "invalid", due, old)):
            if stamp is None:
                market.pop("last_attempt_at")
            else:
                market["last_attempt_at"] = stamp
            with page.expect_response("**/market-health.json") as response:
                page.goto(f"{base}/{language}?market=us&stamp_case={index}#risk-outlook")
            assert response.value.json()["markets"]["us"].get("last_attempt_at") == stamp
            expect(page.locator("#risk-outlook")).to_be_visible()
            values = [f"{current['trailing_pct']:.1f}%"]
            if stamp == now:
                values.append(f"{current['forecast_pct']:.1f}%")
            expect(page.locator("#risk-summary .risk-now b")).to_have_text(values)
            expect(page.locator("#score")).to_have_text(f"{record['score']:.1f}")
    finally:
        page.unroute("**/market-health.json")
        page.unroute("**/dashboard.json")


def check_spy_history(page, market, units):
    """Static SPY counts must stay separate from live figures and Taiwan."""
    mode = page.locator("#moves-event")
    if market != "us":
        expect(mode).to_have_count(0)
        return
    period = page.locator("#moves-period")
    values = page.locator("#moves-results b")
    expect(mode).to_have_value("movement")
    expect(values).to_have_text(["42.2%", "15.6%"])
    for label in ("785 / 1,860", "874 / 5,588", "52.7%", "57.8%"):
        expect(page.locator("#moves-results")).to_contain_text(label)
    distribution = page.locator("#moves-breakdown")
    cells = distribution.locator("td")
    buttons = distribution.locator("button")
    expect(buttons).to_have_count(2)
    expect(cells).to_have_text(["27.7%", "8.3%", "57.8%", "84.4%", "14.5%", "7.3%"])
    bar_widths = "cells => cells.map(td => parseFloat(getComputedStyle(td, '::after').width))"
    shares = cells.evaluate_all(bar_widths)
    assert shares[4] > shares[5] > 0
    buttons.last.press("Enter")
    expect(buttons.last).to_be_focused()
    expect(buttons.last).to_have_attribute("aria-pressed", "true")
    expect(cells).to_have_text(["516", "466", "1,075", "4,714", "269", "408"])
    counts = cells.evaluate_all(bar_widths)
    assert 0 < counts[4] < counts[5]
    period.select_option("long")
    expect(values).to_have_text(["42.2%", "14.2%"])
    expect(cells).to_have_text(["516", "492", "1,076", "5,478", "269", "416"])
    buttons.first.click()
    expect(cells).to_have_text(["27.7%", "7.7%", "57.8%", "85.8%", "14.5%", "6.5%"])
    expect(page.locator("#moves-results")).to_contain_text("2025-12-31")
    mode.select_option("stress")
    expect(distribution).to_be_hidden()
    expect(values).to_have_text(["59.5%", "11.8%"])
    mode.select_option("movement")
    period.select_option("omit")
    expect(values).to_have_text(["41.2%", "15.0%"])
    mode.select_option("stress")
    expect(values).to_have_text(["58.7%", "11.9%"])
    period.select_option("all")
    units.nth(1).click()
    expect(values).to_have_text(["59.6%", "13.5%"])
    units.nth(0).click()
    mode.select_option("distance")
    expect(distribution).to_be_hidden()
    expect(page.locator("#moves-results")).to_be_hidden()
    expect(page.locator("#risk-history")).to_be_visible()


def check_return_history(page, market, units):
    """The historical log-return comparison has its own time period and fixed unit."""
    current, earlier, excluded = {
        "us": (["5.12", "2.62"], ["3.95", "3.98"], ["4.71", "2.50"]),
        "tw": (["6.22", "3.61"], ["6.92", "6.23"], ["5.58", "3.42"]),
    }[market]
    chart = page.locator("#risk-history")
    values = chart.locator(".departure-row b")
    periods = chart.locator("button")
    omit = chart.locator("input[type=checkbox]")
    expect(values).to_have_text(current)
    omit.check()
    expect(values).to_have_text(excluded)
    units.nth(1).click()
    expect(values).to_have_text(excluded)
    periods.nth(1).press("Enter")
    expect(periods.nth(1)).to_have_attribute("aria-pressed", "true")
    expect(omit).to_be_disabled()
    expect(values).to_have_text(earlier)
    periods.nth(0).click()
    expect(omit).to_be_checked()
    expect(values).to_have_text(excluded)
    omit.uncheck()
    expect(values).to_have_text(current)
    units.nth(0).click()


def check_risk_and_costs(page, research, market, timely):
    if risk := research.get("volatility", {}).get(market):
        current = risk["current"]
        page.locator("#risk-outlook summary").click()
        controls = page.locator("#risk-scale button")
        projected = timely and current["status"] == "estimated"
        value = current["forecast_pct"] if projected else current["trailing_pct"]
        expect(page.locator("#risk-brief b")).to_have_text(f"{value:.1f}%")
        controls.nth(1).click()
        expect(controls.nth(1)).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#risk-brief b")).to_have_text(f"{value*(20/252)**.5:.1f}%")
        controls.nth(0).press("Enter")
        expect(page.locator("#risk-brief b")).to_have_text(f"{value:.1f}%")
        check_spy_history(page, market, controls)
        check_return_history(page, market, controls)
        page.locator("#risk-outlook summary").click()
    if "behavior" not in research:
        return
    page.locator("#news-study summary").click()
    pair = {"tw": "mini", "us": "breadth"}.get(market, "close")
    expect(page.locator("#news-pair")).to_have_value(pair)
    data = research["behavior"][market][pair]
    for target in ("return", "risk", "severe"):
        page.locator("#news-"+target).click()
        row = data["terminal" if target == "return" else target]
        digits = 3 if target == "return" else 4
        expected = [f"{row[k]:.{digits}f}" for k in ("naive", "control", "model")]
        expect(page.locator("#news-result b")).to_have_text(expected)
        if target != "return":
            expected = [str(r[k]) for k in ("alerts", "hits", "false_alarms", "missed") for r in row["alerts"]]
            expect(page.locator("#news-result td")).to_have_text(expected)
        for fund, costs in row["etf"].items():
            if market == "tw":
                page.locator("#trade-fund").select_option(fund)
            for rate, sim in costs.items():
                button = page.locator(f'#trade-view button[value="{rate}"]')
                button.click()
                expect(button).to_have_attribute("aria-pressed", "true")
                expect(page.locator(".trade-hold b")).to_have_text(f'{sim["hold"]} / {sim["phases"]}')
    page.locator("#news-pair").select_option("levels")
    expect(page.locator("#trade-view")).to_be_hidden()
    expect(page.locator("#news-severe")).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.locator("#news-study summary").click()


def check_receipt_counts(page):
    # Synthetic rows use a detached view. No published score or DOM node is replaced.
    result = page.evaluate("""() => {
        const row = {recorded_at:'2025-03-03T22:00Z', entry_date:'2025-03-04', end_date:'2025-04-01',
            settled_at:'2025-04-01T22:00Z', return_pct:0, estimates:{history:0, price:-0.5, heat:1}};
        function summary(sample) {
            const forward = {[key]:{'2025-03-03':sample}};
            const {view} = forwardCheck({source:{timezone:'UTC'}}, {forward});
            return {
                counts: Array.from(view.querySelectorAll('.receipt-counts dd'), el => el.textContent),
                errors: Array.from(view.querySelectorAll('.receipt-errors dd'), el => el.textContent),
                incomplete: view.textContent.includes('undefined')
            };
        }
        return [summary(row), summary({...row, end_date:null}), summary({...row, estimates:null})];
    }""")
    assert result == [
        {"counts": ["1", "1", "1"], "errors": ["0.00", "0.50", "1.00"], "incomplete": False},
        {"counts": ["1", "0", "0"], "errors": [], "incomplete": False},
        {"counts": ["1", "1", "0"], "errors": [], "incomplete": False},
    ]


def check_prediction(page, market, study, research, mobile):
    header = page.locator("#prediction > summary")
    header.click()
    panel = page.locator("#comparison")
    history = panel.locator("#prediction-history")
    entries = research.get("forward", {}).get(market)
    if entries is not None:
        if market == "tw":
            check_receipt_counts(page)
        live = panel.locator("#prediction-live")
        expect(live).to_be_visible()
        expect(history).to_be_hidden()
        expect(panel).to_contain_text("前瞻追蹤" if mobile else "Forward check")
        settled = [
            row for row in entries.values() if row.get("return_pct") is not None
            and all(row.get(k) for k in ("entry_date", "end_date", "settled_at"))
        ]
        paired = [
            row for row in settled
            if all((row.get("estimates") or {}).get(k) is not None for k in ("history", "price", "heat"))
        ]
        expect(live.locator(".receipt-counts dd")).to_have_text(
            [str(len(group)) for group in (entries, settled, paired)]
        )
        if entries:
            day = live.get_by_role("combobox", name="訊號日" if mobile else "Signal date")
            expect(day).to_have_value(max(entries))
            for selected in (max(entries), min(entries)):
                day.select_option(selected)
                expect(live.locator("time")).to_have_attribute("datetime", entries[selected]["recorded_at"])
        excluded = research.get("excluded_forward", {}).get(market, {})
        if excluded:
            details = live.locator("#receipt-exclusions")
            missing = sorted(set(excluded) - entries.keys())
            toggle = details.locator("summary")
            message = (f"暫報共 {len(excluded)} 天，{len(missing)} 天未確認" if mobile else
                       f"Provisional closes · {len(missing)} of {len(excluded)} unverified")
            expect(toggle).to_have_text(message)
            toggle.click()
            if missing:
                expect(details.locator("p")).to_have_text(", ".join(missing))
            else:
                expect(details.locator("p")).to_have_count(0)
            toggle.click()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        panel.locator('[aria-controls="prediction-history"]').click()
        expect(live).to_be_hidden()
    expect(history).to_be_visible()
    expect(history).to_contain_text(f"{study['ic']:+.3f}")
    expect(history).to_contain_text(f"{study['n']:,}")
    if research:
        expected = research["comparison"]["markets"][market]["mae"]["scaled"]
        expect(history).to_contain_text(f"{expected:.2f}")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if entries is not None:
        panel.locator('[aria-controls="prediction-live"]').click()
        expect(live).to_be_visible()
        if entries:
            expect(day).to_have_value(min(entries))
    header.click()


def exercise(browser, base, site, evidence, *, mobile):
    context = browser.new_context(viewport=dict(width=390, height=844) if mobile else dict(width=1440, height=900),
                                  is_mobile=mobile, has_touch=mobile, accept_downloads=True, reduced_motion="reduce")
    page = context.new_page()
    language = "tw.html" if mobile else "index.html"
    page.goto(f"{base}/{language}?market=tw")
    expect(page.locator("#observation")).to_be_visible()
    expect(page.locator("#score")).to_have_text(re.compile(r"^\d+\.\d$"))
    expect(page.locator("#observation-date")).to_have_text(re.compile(r"^\d{4}-\d{2}-\d{2}$"))
    expect(page.locator("#observation-source")).not_to_be_empty()
    labels = ("14 交易日 RSI", "收盤占近期高點", "20 交易日漲跌幅") if mobile else (
        "14-session RSI", "Close as % of recent high", "20-session price change",
    )
    expect(page.locator("#drivers .driver > span")).to_have_text(list(labels))
    expect(page.locator("#formula-note")).to_contain_text("未取位的分項貢獻" if mobile else "unrounded contributions")
    for details in ("observation", "snapshot", "download", "research", "context"):
        expect(page.locator(f"#{details}-details")).not_to_have_attribute("open", "")
    expect(page.locator("#metadata")).to_be_hidden()

    expect(page.locator("html")).to_have_css("background-color", "rgb(13, 17, 23)")
    expect(page.locator(".hero")).to_have_css("background-color", "rgb(22, 27, 34)")
    thermometer = page.locator("#scale")
    expect(thermometer).to_be_visible()
    dimensions = thermometer.bounding_box()
    assert dimensions["width"] > 8 * dimensions["height"], dimensions
    assert thermometer.evaluate(
        "(canvas) => canvas.getContext('2d').getImageData(canvas.width/2,canvas.height/2,1,1).data[3] > 0"
    )
    latest = page.locator("#score").inner_text()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if mobile:
        skip = page.locator(".skip")
        if browser.browser_type.name == "webkit":
            # WebKit's default keyboard preference excludes links from Tab order.
            skip.focus()
        else:
            page.keyboard.press("Tab")
        expect(skip).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator("#main")).to_be_focused()
        page.wait_for_function("""() =>
            document.querySelector('#market-title').getBoundingClientRect().top >=
            document.querySelector('#markets').getBoundingClientRect().bottom
        """, timeout=3000)
    page.evaluate("window.scrollTo(0,0)")
    exercise_overview(page, mobile=mobile)
    cursor_date = exercise_taiex_cursor(page, site, evidence, mobile=mobile, engine=browser.browser_type.name)
    previous = page.locator("#history-prev")
    previous.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#snapshot-detail")).to_be_hidden()
    page.locator("#snapshot-details > summary").click()
    expect(page.locator("#snapshot-detail")).to_be_visible()
    expect(page.locator("#snapshot-detail")).not_to_be_empty()
    page.locator("#observation-details > summary").click()
    expect(page.locator("#metadata")).to_be_visible()
    expect(page.locator("#metadata")).to_contain_text(page.locator("#observation-date").inner_text())
    page.locator("#observation-details .source-note").focus()
    page.keyboard.press("Enter")
    expect(page.locator("main.note")).to_be_visible()
    page.go_back()
    expect(page.locator("#trend-periods")).to_be_visible()
    page.locator("#download-details > summary").click()
    expect(page.locator("#range-start")).to_be_visible()

    assert page.locator("#score").inner_text() == latest

    dates = page.locator("#history-date option").evaluate_all("(options)=>options.map(x=>x.value)")
    start, end = dates[-4], dates[-2]
    page.locator("#range-start").fill(start)
    page.locator("#range-end").fill(end)
    raw = download(page, "#download-observations")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    assert rows and all(row["market"] == "tw" and start <= row["session_date"] <= end for row in rows)
    assert "original_published_close_score" in rows[0] and "recomputed_close_score" in rows[0]
    assert {"source_close", "source_symbol", "source_auto_adjust", "rsi_weight"} <= rows[0].keys()
    pointer = json.loads((site/"data/current.json").read_bytes())
    version = pointer["version"]
    market_records = json.loads((site / "data" / pointer["dashboard"]).read_bytes())["markets"]
    health = json.loads((site / "data/market-health.json").read_bytes())["markets"]
    overlay = site / "data/local-research.json"
    publication = json.loads((site / "data" / pointer["dashboard"]).with_name("v1.json").read_bytes())
    research = publication.get("public_validation", {})
    studies = json.loads(overlay.read_bytes())["research"].get("price_study", {}) if overlay.exists() else research.get("price_study", {})
    with ZipFile(io.BytesIO(download(page, "#download-bundle"))) as archive:
        assert json.loads(archive.read("manifest.json"))["version"] == version
        assert json.loads(archive.read("dashboard.json"))["version"] == version
        public_rows = csv.DictReader(io.StringIO(archive.read("observations.csv").decode("utf-8-sig")))
        assert list(rows[0]) == public_rows.fieldnames
        assert rows == [r for r in public_rows if r["market"] == "tw" and start <= r["session_date"] <= end]
    for market in ("us", "jp", "kr", "eu", "tw"):
        switch = page.locator(f'#markets [data-market="{market}"]')
        switch.tap() if mobile else switch.click()
        expect(page.locator("#observation")).to_be_visible()
        latest_market = market_records[market]
        expect(page.locator("#ticker")).to_be_visible()
        expect(page.locator("#observation-date")).to_have_text(latest_market["observed_date"])
        expect(page.locator("#score")).to_have_text(f"{latest_market['score']:.1f}")
        expect(switch.locator("b")).to_have_text(f"{latest_market['score']:.1f}")
        expect(switch.locator("time")).to_have_attribute("datetime", latest_market["observed_date"])
        expected_state = health[market]["status"]
        if expected_state in {"verified", "closed"} and page.evaluate("due => Date.now() > Date.parse(due)", latest_market["next_due_at"]):
            expected_state = "overdue"
        if expected_state in {"verified","closed"} and page.evaluate(
                "stamp => Date.now()-Date.parse(stamp)>21600000", health[market].get("last_attempt_at")):
            expected_state = "stale"
        expect(switch).to_have_attribute("data-state", expected_state)
        if expected_state == "closed":
            expect(page.locator("#freshness")).to_have_text("沿用前次收盤" if mobile else "Using last close")
        if recent := health[market].get("recent"):
            expect(page.locator("#coverage")).to_contain_text(f"{recent['received']}/{recent['sessions']}")
            if recent.get("missing_dates"):
                expect(switch.locator(".market-state svg")).to_be_visible()
                if expected_state in {"verified", "closed"}:
                    expect(switch.locator("time")).not_to_have_class(re.compile("sr-only"))
                page.locator("#coverage-jump").click()
                expect(page.locator("#metadata")).to_be_visible()
                for day in recent["missing_dates"]:
                    expect(page.locator("#metadata")).to_contain_text(day)
                    row = next((r for r in publication["trends"][market]["rows"] if r["date"] == day), {})
                    if row.get("score_status") == "recomputed":
                        label = "不列入前瞻" if mobile else "Excluded from forward check"
                        expect(page.locator("#metadata")).to_contain_text(f"{day} · {row['score']:.1f} · {label}")
                page.locator("#observation-details > summary").click()
        if market in studies and studies[market]["calibration"] == latest_market["calibration"]["sha256"]:
            check_prediction(page, market, studies[market], research, mobile)
        check_risk_and_costs(page, research, market, expected_state in {"verified", "closed", "pending"})
        if "heat" in research:
            report = research["heat"]["markets"][market]
            check_mix(page, mobile)
            page.locator("#similar").click()
            expect(page.locator("#similar-panel")).to_contain_text(str(report["current"]["sample"]["n"]))
            page.locator("#blind").click()
            expect(page.locator("#similar-panel")).to_be_hidden()
            dates = set()
            for i in range(3):
                expect(page.locator("#revealed-return")).to_have_count(0)
                choice = page.locator("#choose-up" if i % 2 == 0 else "#choose-down")
                choice.tap() if mobile else choice.press("Enter")
                expect(page.locator("#revealed-return")).to_be_visible()
                reveal = page.locator("#blind-panel [role=status]").inner_text()
                case = next(row for row in report["cards"] if row["date"] in reveal)
                assert case["entry"] in reveal and case["end"] in reveal and case["date"] not in dates
                assert f"{case['actual']:+.2f}%" in reveal
                dates.add(case["date"])
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                if market == "tw" and i == 0:
                    page.locator("#lab").screenshot(path=evidence / f"lab-{browser.browser_type.name}-{mobile}.png")
                page.locator("#next-case").click()
            expect(page.locator("#choose-up")).to_be_visible()
            page.locator("#blind").click()
    page.locator("#research-details > summary").click()
    expect(page.locator("#backtest")).to_be_visible()
    expect(page.locator("#stats")).to_be_visible()
    page.locator("#research-details > summary").click()
    page.locator("#context-details > summary").click()
    expect(page.locator("#event-slot .context-card")).to_be_visible()
    page.locator("#context-details > summary").click()
    for section in ("#event-slot", "#retail-brief"):
        expect(page.locator(section)).not_to_be_empty()
    page.evaluate("window.scrollTo(0,0)")
    page.screenshot(path=evidence/f"{browser.browser_type.name}-{'mobile' if mobile else 'desktop'}.png", full_page=True)

    # A newly completed check must preserve any in-progress historical inspection.
    revised = json.loads((site/"data/market-health.json").read_bytes())
    revised["markets"]["tw"]["last_attempt_at"] = "2027-01-05T10:00:00Z"
    page.route("**/market-health.json", lambda route: route.fulfill(json=revised))
    page.locator("#history-prev").click()
    selected = page.locator("#history-date").input_value()
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(page.locator("#refresh-note button")).to_be_visible()
    expect(page.locator("#refresh-note")).to_contain_text("更新狀態有變動" if mobile else "Update status changed")
    expect(page.locator("#history-date")).to_have_value(selected)
    with page.expect_navigation():
        page.locator("#refresh-note button").click()
    expect(page.locator("#observation-date")).to_have_text(market_records["tw"]["observed_date"])
    page.unroute("**/market-health.json")

    revised["markets"]["tw"]["last_attempt_at"] = "2001-01-01T00:00:01Z"
    page.route("**/market-health.json", lambda route: route.fulfill(json=revised))
    page.reload()
    expect(page.locator('#markets [data-market="tw"]')).to_have_attribute("data-state", re.compile("stale|overdue"))
    expect(page.locator("#score")).to_have_text(re.compile(r"^\d+\.\d$"))
    page.unroute("**/market-health.json")
    page.route("**/v1.json", lambda route: route.fulfill(status=503, body="intentional optional failure"))
    page.reload()
    expect(page.locator("#score")).to_have_text(re.compile(r"^\d+\.\d$"))
    expect(page.locator("#download-observations")).to_be_disabled()
    expect(page.locator("#lab")).to_be_hidden()
    page.unroute("**/v1.json")
    mixed = dict(status="failed", base_version=version, published_version=version,
                 market_results={"us": {"status": "verified"}, "tw": {"status": "failed"}})
    page.route("**/update_status.json", lambda route: route.fulfill(json=mixed))
    page.goto(f"{base}/{language}?market=us")
    expect(page.locator("#score")).to_have_text(re.compile(r"^\d+\.\d$"))
    expect(page.locator('#markets [data-market="tw"]')).to_have_attribute("data-state", "failed")
    expect(page.locator("#alert")).to_be_hidden()
    page.goto(f"{base}/{language}?market=tw")
    expect(page.locator("#alert")).to_be_visible()
    expect(page.locator("#freshness")).to_contain_text("失敗" if mobile else "failed")
    page.unroute("**/update_status.json")

    check_risk_freshness(page, base, language, market_records, health, research, version)

    # Test the widest score with matching in-memory fixtures only.
    dashboard_path = site / "data" / pointer["dashboard"]
    maximum = json.loads(dashboard_path.read_bytes())
    extension = json.loads(dashboard_path.with_name("v1.json").read_bytes())
    record = maximum["markets"]["tw"]
    record["score"] = 100.0
    extension["snapshots"]["tw"][record["observed_date"]]["score"] = 100.0
    page.route("**/dashboard.json", lambda route: route.fulfill(json=maximum))
    page.route("**/v1.json", lambda route: route.fulfill(json=extension))
    page.goto(f"{base}/{language}?market=tw")
    expect(page.locator("#score")).to_have_text("100.0")
    check_hierarchy(page)
    context.close()
    return dict(browser=browser.browser_type.name, device="mobile" if mobile else "desktop", version=version,
                languages=language, cursor_date=cursor_date, window=[start,end], downloaded_rows=len(rows),
                markets=5, optional_failure="PASS")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args=parser.parse_args()
    args.evidence.mkdir(parents=True, exist_ok=True)
    server=ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=args.site))
    runner=Thread(target=server.serve_forever, daemon=True)
    runner.start()
    base=f"http://127.0.0.1:{server.server_port}"
    try:
        with sync_playwright() as playwright:
            results=[]
            for browser_type in (playwright.chromium, playwright.webkit):
                with browser_type.launch() as browser:
                    results.extend(exercise(browser,base,args.site,args.evidence,mobile=m) for m in (True,False))
    finally:
        server.shutdown()
        server.server_close()
        runner.join()
    (args.evidence/"browser.json").write_text(json.dumps(results, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(results))


if __name__ == "__main__":
    main()
