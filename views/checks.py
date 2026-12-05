"""
views/checks.py — «Επιταγές»: ΗΜΕΡΟΛΟΓΙΟ μήνα.

Κάθε επιταγή μπαίνει ΣΤΗ ΜΕΡΑ ΤΗΣ ΠΛΗΡΩΜΗΣ (όπως το ημερολόγιο του Portal):
  • πραγματική (από την τιμολόγηση της ΑΒ) → γεμάτη χρυσή
  • πρόβλεψη (περσινές αγορές του δεκαημέρου) → διακεκομμένη με «~»
  • τελείες = πάγια / πάροχοι της ίδιας μέρας (ίδια χρώματα με τα «Πάγια»)
Από 15/12/2026 οι επιταγές πέφτουν 5 / 15 / 25 κάθε μήνα (core.metrics.next_pay_dates).
Κάτω από το ημερολόγιο: όλες οι μέρες του μήνα με κινήσεις, με λεπτομέρειες.

Το «πόσο φτάνει το ταμείο» ζει πλέον ΜΟΝΟ στην «Πρόβλεψη» (υπολογίζει και τις
πωλήσεις ως τη λήξη — πιο σωστό από την παλιά «δεξαμενή» που ήταν εδώ).
"""

from __future__ import annotations

import calendar
import html
from datetime import date

import pandas as pd
import streamlit as st

from core.metrics import check_cutoff, month_name
from ui import components as c

_WD = ["Δευ", "Τρι", "Τετ", "Πεμ", "Παρ", "Σαβ", "Κυρ"]
CHECK_COLOR = "#c8992e"


def _short(v: float) -> str:
    """81.584,88 → «81,6χ» (για το κελί στο κινητό)."""
    return (f"{v / 1000:.1f}χ" if v >= 1000 else f"{v:.0f}").replace(".", ",")


@st.cache_data(ttl=600, show_spinner=False)
def _projected(df_t: pd.DataFrame, today: date, until: date) -> list:
    """Προβλεπόμενες επιταγές (μετά την τελευταία πραγματική) ως το `until`."""
    from core.metrics import project_checks_to_year_end
    from core.sheets import load_agores, load_invoices
    if df_t.empty:
        return []
    last_real = pd.Timestamp(df_t["check_date"].max()).date()
    if until <= last_real:
        return []
    try:
        return project_checks_to_year_end(df_t, today, last_real, until,
                                          df_agores=load_agores(), df_invoices=load_invoices())
    except Exception:
        return []


def _events(df_t: pd.DataFrame, today: date, y: int, m: int) -> dict:
    """{μέρα: [γεγονότα]} για τον μήνα. Γεγονός: kind (check/est/pagio), label, amount, detail, color, past."""
    first, last = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    cutoff = check_cutoff(today).date()
    ev: dict[int, list] = {}

    real = df_t[(df_t["check_date"] >= pd.Timestamp(first)) & (df_t["check_date"] <= pd.Timestamp(last))]
    for _, r in real.sort_values("check_date").iterrows():
        d = r["check_date"].date()
        ev.setdefault(d.day, []).append({
            "kind": "check", "label": "Επιταγή", "amount": float(r["amount"]), "color": CHECK_COLOR,
            "detail": f"αγορές {str(r.get('period') or '').strip() or '—'} · πραγματική (τιμολόγηση ΑΒ)",
            "past": d < cutoff})

    for p in _projected(df_t, today, last):
        d = p["date"]
        if first <= d <= last:
            ev.setdefault(d.day, []).append({
                "kind": "est", "label": "~ Επιταγή (πρόβλεψη)", "amount": float(p["amount"]), "color": CHECK_COLOR,
                "detail": f"αγορές {p.get('period', '')} · {p.get('basis', '')}", "past": False})

    try:
        from core.sheets import load_pagia_all, load_providers
        from views.pagia import _kind_color, _ref_label
        provs = {x["name"] for x in load_providers()}
        dfp = load_pagia_all(today)
        if not dfp.empty:
            sub = dfp[dfp["pay_date"].notna() & (dfp["pay_date"] >= pd.Timestamp(first))
                      & (dfp["pay_date"] <= pd.Timestamp(last)) & (dfp["amount"] > 0)]
            for (kind, ts), grp in sub.groupby(["kind", "pay_date"], sort=False):
                d = ts.date()
                paid = bool(grp["paid"].astype(bool).any()) if "paid" in grp.columns else False
                refs = " · ".join(sorted({_ref_label(r) for r in grp["ref"]}))
                ev.setdefault(d.day, []).append({
                    "kind": "pagio", "label": kind, "amount": float(grp["amount"].sum()),
                    "color": _kind_color(kind, provs),
                    "detail": refs + (" · ✓ προπληρώθηκε" if paid else ""), "past": d < today or paid})
    except Exception:
        pass
    return ev


def render(df_t: pd.DataFrame, today: date) -> None:
    if df_t.empty:
        c.empty("Δεν υπάρχουν τιμολογήσεις ακόμη", "Οι επιταγές έρχονται αυτόματα κάθε 2 ώρες.")
        return

    # ── Μήνας (‹ ›) ──
    off = st.session_state.get("chk_cal_off", 0)
    k = today.year * 12 + today.month - 1 + off
    y, m = k // 12, k % 12 + 1
    ev = _events(df_t, today, y, m)
    checks = [e for day in ev.values() for e in day if e["kind"] in ("check", "est")]
    total = sum(e["amount"] for e in checks)
    with st.container(horizontal=True, vertical_alignment="center"):
        if st.button("‹", key="chk_prev", help="Προηγούμενος μήνας"):
            st.session_state["chk_cal_off"] = off - 1
            st.rerun()
        st.markdown(f'<div class="cal-title">{month_name(m)} {y}<span>{len(checks)} επιταγές · '
                    f'{c.eur(total)}</span></div>', unsafe_allow_html=True)
        if st.button("›", key="chk_next", help="Επόμενος μήνας"):
            st.session_state["chk_cal_off"] = off + 1
            st.rerun()
    if off and st.button("Σήμερα", key="chk_today"):
        st.session_state["chk_cal_off"] = 0
        st.rerun()

    # ── Το ημερολόγιο ──
    cells = "".join(f'<div class="cal-wd">{w}</div>' for w in _WD)
    lead = date(y, m, 1).weekday()
    cells += '<div class="cal-d cal-out"></div>' * lead
    for day in range(1, calendar.monthrange(y, m)[1] + 1):
        dt = date(y, m, day)
        items = ev.get(day, [])
        inner = ""
        for e in [e for e in items if e["kind"] in ("check", "est")]:
            cls = "cal-chk" + (" cal-est" if e["kind"] == "est" else "") + (" cal-past" if e["past"] else "")
            inner += (f'<div class="{cls}"><span class="full">{c.eur(e["amount"])}</span>'
                      f'<span class="short">{"~" if e["kind"] == "est" else ""}{_short(e["amount"])}</span></div>')
        dots = "".join(f'<span class="cal-dot" style="background:{e["color"]}" title="{html.escape(e["label"])}"></span>'
                       for e in items if e["kind"] == "pagio")
        if dots:
            inner += f'<div class="cal-dots">{dots}</div>'
        cls = "cal-d" + (" cal-today" if dt == today else "") + (" cal-gone" if dt < today else "")
        cells += f'<div class="{cls}"><span class="cal-n">{day}</span>{inner}</div>'
    cells += '<div class="cal-d cal-out"></div>' * ((7 - (lead + calendar.monthrange(y, m)[1]) % 7) % 7)
    c.html(f'<div class="cal-grid">{cells}</div>'
           '<div class="cal-legend"><span><i class="cal-chk lg">επιταγή</i> πραγματική</span>'
           '<span><i class="cal-chk cal-est lg">~ επιταγή</i> πρόβλεψη</span>'
           '<span><i class="cal-dot"></i> πάγια / πάροχοι</span></div>')

    # ── Λεπτομέρειες: όλες οι μέρες με κινήσεις ──
    if not ev:
        st.caption("Καμία επιταγή ή πληρωμή αυτόν τον μήνα.")
    else:
        rows = []
        for day in sorted(ev):
            dt = date(y, m, day)
            items = sorted(ev[day], key=lambda e: (e["kind"] == "pagio", -e["amount"]))
            lines = "".join(
                f'<div class="cal-it{" cal-past" if e["past"] else ""}">'
                f'<span class="cal-dot" style="background:{e["color"]}"></span>'
                f'<span><b>{html.escape(e["label"])}</b><span class="cal-sub">{html.escape(e["detail"])}</span></span>'
                f'<span class="cal-amt">{c.eur(e["amount"])}</span></div>' for e in items)
            rows.append(f'<div class="cal-day{" cal-day-today" if dt == today else ""}">'
                        f'<div class="cal-dl">{_WD[dt.weekday()]} {dt:%d/%m}'
                        f'{" · σήμερα" if dt == today else ""}</div>{lines}</div>')
        c.html('<div class="cal-list">' + "".join(rows) + "</div>")
    st.caption("Το «πόσο φτάνει το ταμείο» στις επόμενες επιταγές → σελίδα «Πρόβλεψη».")
