"""
views/month.py — Μήνας.

Η οικονομική εικόνα μιας περιόδου, γραμμή-γραμμή:

    Πωλήσεις περιόδου  −  Επιταγή  −  Έξοδα  =  Τι μένει

Το «τι μένει» είναι το μόνο νούμερο που ενδιαφέρει στο τέλος της μέρας.
Τα «Αρ. επιταγής» και «Έξοδα» τα γράφεις εσύ και αποθηκεύονται στο Sheet.

┌────────────────────────────────────────────────────────────────────────────┐
│ ΔΥΟ ΠΑΓΙΔΕΣ ΠΟΥ ΑΠΟΦΕΥΓΟΝΤΑΙ ΕΔΩ                                          │
│                                                                            │
│ 1. ΜΝΗΜΗ — ΕΝΑ data_editor, όχι text_input ανά γραμμή.                     │
│    Το παλιό loop με st.columns + st.text_input έφτιαχνε εκατοντάδες        │
│    widgets και έριχνε το Streamlit Cloud (segmentation fault).             │
│                                                                            │
│ 2. ΑΤΕΡΜΟΝΟΣ ΒΡΟΧΟΣ — ΔΕΝ συγκρίνουμε DataFrames για να δούμε τι άλλαξε.   │
│    Το data_editor γράφει στο session_state ΑΚΡΙΒΩΣ ποια γραμμή και ποια    │
│    στήλη πείραξε ο χρήστης. Αυτή είναι η αλήθεια.                          │
│                                                                            │
│    Αν αντ' αυτού συγκρίναμε «πριν» με «μετά»:                              │
│      γράφω στο Sheet → rerun → το cache (300s) δεν έχει φρεσκάρει →        │
│      οι πίνακες διαφέρουν → γράφω ξανά → rerun → ... για πάντα.            │
└────────────────────────────────────────────────────────────────────────────┘
"""

from datetime import date

import pandas as pd
import streamlit as st

from core.config import MONTHS_GR
from core.metrics import (
    as_dates, month_rows, purchase_period, cash_runway, last_sent_check, upcoming_checks,
)
from core.sheets import update_timologiseis_field, load_setting, save_setting
from ui import components as c


EDITOR_KEY = "month_editor"
CASH_SETTING = "cash_on_hand"   # κλειδί στο φύλλο settings για το ταμείο
FIXED_SETTING = "fixed_expenses"  # κλειδί για τα πάγια έξοδα (JSON)

COLS = ["Ημ. επιταγής", "Επιταγή", "Πωλήσεις περιόδου",
        "Μένει", "Αρ. επιταγής", "Voucher", "Ημερομηνία"]

# Ποιες στήλες γράφονται πίσω στο Sheet, και σε ποιο πεδίο.
EDITABLE = {
    "Αρ. επιταγής": "check_number",
    "Voucher": "voucher",
    "Ημερομηνία": "sent_date",
}


def render(df_t: pd.DataFrame, df_s: pd.DataFrame, today: date) -> None:
    if df_t.empty:
        c.empty("Δεν υπάρχουν τιμολογήσεις ακόμη")
        return

    year, month, ascending = _filters(df_t, today)

    from core.sheets import load_agores
    agores = load_agores()
    rows = month_rows(df_t, df_s, year, month, df_agores=agores)

    # ── ΤΙ ΕΧΕΙΣ ΜΠΡΟΣΤΑ ΣΟΥ, ΚΑΙ ΣΤΗ ΝΕΑ ΧΡΟΝΙΑ ──
    # Ως τις 31/12 η σελίδα ανοίγει στην τρέχουσα χρονιά — αλλά οι επιταγές του
    # επόμενου έτους που ΕΧΟΥΝ ΗΔΗ ΕΡΘΕΙ (π.χ. 05/01) είναι κι αυτές «επόμενες».
    # Μπαίνουν στον πίνακα (για αριθμό επιταγής/voucher), ΟΧΙ στα σύνολα πάνω.
    # Από 01/01 η σελίδα ανοίγει μόνη της στη νέα χρονιά (default = σημερινό έτος).
    extra = []
    if year == today.year and not month:
        extra = month_rows(df_t, df_s, year + 1, None, df_agores=agores)

    if not rows and not extra:
        label = f"το {year}" if not month else f"τον {MONTHS_GR[month - 1]} {year}"
        c.empty(f"Καμία επιταγή που έχει έρθει για {label}")
        _projected(df_t, df_s, today, year, month, agores)
        return

    summary_rows = list(rows)
    rows = rows + extra
    rows.sort(key=lambda r: r["check_date"], reverse=not ascending)

    # Ό,τι πάτησε ο χρήστης στην προηγούμενη εκτέλεση, γράφεται τώρα.
    fresh_vouchers = _flush(rows)

    if summary_rows:
        _summary(summary_rows)
        _pagia_net(summary_rows, year, month, today)
    if extra:
        c.note(f"Στον πίνακα είναι και <b>{len(extra)}</b> "
               f"{'επιταγή' if len(extra) == 1 else 'επιταγές'} του {year + 1} που "
               f"{'έχει' if len(extra) == 1 else 'έχουν'} ήδη έρθει — δεν μετράνε στα σύνολα του {year}.",
               "info")

    # ── ΤΑΜΕΙΟ ──
    #
    # Το ταμείο μπαίνει πάνω από τον πίνακα, η σύνοψη κάλυψης κάτω. (Η κάλυψη
    # φαίνεται και στην Επισκόπηση και στις Επιταγές — όχι ως στήλη του πίνακα.)
    cash = _cash_input(key="month")
    runway = cash_runway(df_t, today, cash)

    sent_until = last_sent_check(df_t, fresh_vouchers)
    _editor(rows, df_t, today, sent_until)
    _runway_summary(runway)
    _projected(df_t, df_s, today, year, month, agores)


def _projected(df_t: pd.DataFrame, df_s: pd.DataFrame, today: date, year: int,
               month: int, agores: pd.DataFrame) -> None:
    """
    ΠΡΟΒΛΕΠΟΜΕΝΕΣ ΕΠΙΤΑΓΕΣ (δεν έχουν έρθει ακόμη) — ίδια νούμερα με την Πρόβλεψη.

    Ξεχωριστός πίνακας, ΧΩΡΙΣ επεξεργασία: μια προβλεπόμενη επιταγή δεν πρέπει
    να γραφτεί ποτέ στο Sheet. Μόλις έρθει το Excel της, φεύγει από εδώ και
    μπαίνει στον πάνω πίνακα μόνη της.
    """
    import calendar as _cal
    from datetime import timedelta
    from core.metrics import project_checks_to_year_end, sales_between, last_year
    from core.sheets import load_invoices

    if df_t.empty:
        return
    real = sorted(as_dates(df_t["check_date"]))
    last_real = real[-1]
    if month:
        start, end = date(year, month, 1), date(year, month, _cal.monthrange(year, month)[1])
    else:
        start, end = date(year, 1, 1), date(year, 12, 31)
    if year == today.year and not month:
        end = max(end, today + timedelta(days=90))    # και οι πρώτες του νέου έτους
    if end <= max(today, last_real):
        return

    proj = project_checks_to_year_end(df_t, today, last_real, end, agores, load_invoices())
    proj = [p for p in proj if start <= p["date"] <= end]
    if not proj:
        return

    dates = real + [p["date"] for p in proj]
    lines, total = [], 0.0
    for p in proj:
        prev = max(d for d in dates if d < p["date"])
        ly = sales_between(df_s, last_year(prev), last_year(p["date"] - timedelta(days=1)))
        total += p["amount"]
        lines.append(
            f'<tr><td class="day"><b>~{p["date"]:%d/%m/%Y}</b></td>'
            f'<td class="v now">{c.eur(p["amount"])}</td>'
            f'<td class="v then">{p["period"]}</td>'
            f'<td class="v then">{prev:%d/%m}–{p["date"] - timedelta(days=1):%d/%m}: {c.eur(ly)}</td>'
            f'<td class="v then" style="text-align:left">{p.get("basis", "")}</td></tr>'
        )
    c.section("Προβλεπόμενες επιταγές · δεν έχουν έρθει ακόμη")
    c.html(
        '<div class="tbl3-wrap"><table class="tbl3">'
        '<thead><tr><th class="day">Ημ. επιταγής</th><th class="now">~Ποσό</th>'
        '<th class="then">Αγορές</th><th class="then">Πωλήσεις ημερών της · πέρσι</th>'
        '<th class="then">Από πού</th></tr></thead>'
        f'<tbody>{"".join(lines)}</tbody>'
        f'<tfoot><tr style="border-top:2px solid currentColor"><td class="day"><b>Σύνολο</b></td>'
        f'<td class="v now"><b>{c.eur(total)}</b></td><td></td><td></td><td></td></tr></tfoot>'
        '</table></div>'
    )
    st.caption("Ίδιος υπολογισμός με την Πρόβλεψη: φετινά Παραστατικά για όσες μέρες "
               "πέρασαν, περσινές αγορές του ίδιου δεκαημέρου για τις υπόλοιπες.")


# ══════════════════════════════════════════════════════════════════════════════
# ΤΑΜΕΙΟ — θυμάται την τελευταία τιμή, αλλάζει χειροκίνητα
# ══════════════════════════════════════════════════════════════════════════════
def _cash_input(key: str) -> float:
    """
    Το διαθέσιμο ταμείο.

    Ζει σε ΔΥΟ σημεία:
      • session_state → να μην ξαναδιαβάζουμε το Sheet σε κάθε rerun
      • φύλλο settings → να θυμάται ακόμα κι αν κλείσεις τον browser

    Ο χρήστης το αλλάζει όποτε θέλει· η αλλαγή αποθηκεύεται μόνη της.
    """
    ss_key = f"cash_{key}"
    if ss_key not in st.session_state:
        saved = load_setting(CASH_SETTING, "0")
        try:
            st.session_state[ss_key] = float(saved)
        except (ValueError, TypeError):
            st.session_state[ss_key] = 0.0

    a, _ = st.columns([1, 2])
    with a:
        cash = st.number_input(
            "💰 Διαθέσιμα μετρητά (€)",
            min_value=-10_000_000.0,
            step=1000.0,
            format="%.0f",
            key=ss_key,
            help="Το ποσό που έχεις τώρα. Μπορεί να είναι και ΑΡΝΗΤΙΚΟ (π.χ. −50000 "
                 "αν χρωστάς από δάνειο). Από αυτό υπολογίζεται ως πού φτάνει στις "
                 "επόμενες επιταγές. Θυμάται την τελευταία τιμή.",
        )

    last = st.session_state.get(f"{ss_key}_saved")
    if cash != last:
        save_setting(CASH_SETTING, str(int(cash)))
        st.session_state[f"{ss_key}_saved"] = cash

    return cash


def _fixed_expenses_input() -> list:
    """
    Πάγια μηνιαία έξοδα — μπαίνουν μία φορά, επαναλαμβάνονται κάθε μήνα.

    Επεξεργάσιμος πίνακας: Υποχρέωση | Ποσό (€) | Μέρα μήνα. Ό,τι γράφεις
    αποθηκεύεται μόνο του (ως JSON στο settings). Η πρόβλεψη τα αφαιρεί στη
    μέρα τους, κάθε μήνα.

    → [{"name": str, "amount": float, "day": int}, ...]
    """
    import json

    if "fixed_exp" not in st.session_state:
        raw = load_setting(FIXED_SETTING, "")
        try:
            data = json.loads(raw) if raw else []
        except (ValueError, TypeError):
            data = []
        if not data:
            data = [
                {"name": "Μισθοδοσία", "amount": 0.0, "day": 30},
                {"name": "ΙΚΑ προσωπικού", "amount": 0.0, "day": 30},
                {"name": "ΦΠΑ", "amount": 0.0, "day": 25},
                {"name": "ΦΜΥ", "amount": 0.0, "day": 20},
                {"name": "Ρεύμα", "amount": 0.0, "day": 15},
                {"name": "Λογιστής", "amount": 0.0, "day": 10},
            ]
        st.session_state["fixed_exp"] = pd.DataFrame(data)

    with st.expander("💳 Πάγια έξοδα μήνα", expanded=False):
        st.caption(
            "Γράψε τις μηνιαίες υποχρεώσεις σου (ποσό και μέρα του μήνα). "
            "Μπαίνουν στην πρόβλεψη και αφαιρούνται στη μέρα τους — κάθε μήνα. "
            "Άφησε το ποσό 0 για όσες δεν ισχύουν."
        )

        edited = st.data_editor(
            st.session_state["fixed_exp"],
            key="fixed_editor",
            width="stretch",
            hide_index=True,
            num_rows="dynamic",
            column_config={
                "name": st.column_config.TextColumn("Υποχρέωση", width="medium"),
                "amount": st.column_config.NumberColumn(
                    "Ποσό (€)", min_value=0.0, step=100.0, format="%.0f"
                ),
                "day": st.column_config.NumberColumn(
                    "Μέρα μήνα", min_value=1, max_value=31, step=1, format="%d"
                ),
            },
        )

        records = edited.to_dict("records")
        # Καθάρισε τιμές NaN/None πριν το JSON — αλλιώς σκάει η αποθήκευση.
        clean_records = [
            {
                "name": str(r.get("name", "") or "").strip(),
                "amount": _safe_float(r.get("amount")),
                "day": _safe_int(r.get("day"), 1),
            }
            for r in records
        ]
        as_json = json.dumps(clean_records, ensure_ascii=False)
        if as_json != st.session_state.get("fixed_exp_saved"):
            save_setting(FIXED_SETTING, as_json)
            st.session_state["fixed_exp_saved"] = as_json

        total = sum(_safe_float(r.get("amount")) for r in records)
        if total > 0:
            c.html(
                f"<div style='margin-top:.5rem;font-size:.85rem;color:var(--muted)'>"
                f"Σύνολο πάγιων/μήνα: <b>{c.eur(total)}</b></div>"
            )

    out = []
    for r in edited.to_dict("records"):
        name = str(r.get("name", "") or "").strip()
        amt = _safe_float(r.get("amount"))
        day = _safe_int(r.get("day"), 1)
        # Κράτα το day μέσα σε λογικά όρια (1-31).
        day = min(max(day, 1), 31)
        if name and amt > 0:
            out.append({"name": name, "amount": amt, "day": day})
    return out


def _safe_float(v) -> float:
    """Μετατρέπει σε float ό,τι κι αν είναι — None, κενό, NaN, κόμμα-δεκαδικό."""
    if v is None:
        return 0.0
    try:
        # NaN (από κενά κελιά pandas) → 0
        if isinstance(v, float) and v != v:
            return 0.0
    except Exception:
        pass
    s = str(v).strip().replace(",", ".")
    if not s or s.lower() in ("nan", "none"):
        return 0.0
    try:
        return float(s)
    except (ValueError, TypeError):
        return 0.0


def _safe_int(v, default: int = 0) -> int:
    """Μετατρέπει σε int ό,τι κι αν είναι — None, κενό, NaN, δεκαδικό."""
    f = _safe_float(v)
    if f == 0.0 and default:
        # Ξεχώρισε «πραγματικό 0» από «κενό» — αν ήταν κενό, βάλε default.
        s = str(v).strip() if v is not None else ""
        if not s or s.lower() in ("nan", "none"):
            return default
    return int(f)


def _runway_summary(runway: dict) -> None:
    """Μία γραμμή: ως πού φτάνει το ταμείο. Κάτω από τον πίνακα."""
    checks = runway["checks"]
    if not checks:
        return
    if runway["cash"] < 0:
        c.note(f"<b>Το ταμείο είναι αρνητικό: {c.eur(runway['cash'])}.</b> Δεν καλύπτεται "
               f"καμία επιταγή από τα μετρητά — δες την Πρόβλεψη για το πότε "
               f"ξαναβγαίνεις θετικός με τις πωλήσεις.", "bad")
        return
    if runway["cash"] == 0:
        return

    fully = runway["fully_covered"]
    partial = next((c for c in checks if c["status"] == "partial"), None)
    idx = next((i for i, c in enumerate(checks, 1) if c["status"] == "partial"), None)

    if runway["surplus"] > 0:
        c.note(
            f"<b>Το ταμείο καλύπτει και τις {fully} επόμενες επιταγές.</b> "
            f"Περισσεύουν <b>{c.eur(runway['surplus'])}</b>.",
            "ok",
        )
    elif partial:
        word = "επιταγή" if fully == 1 else "επιταγές"
        c.note(
            f"<b>Καλύπτεις πλήρως {fully} {word}</b> και φτάνεις ως το "
            f"<b>{int(round(partial['fraction'] * 100))}%</b> της {idx}ης. "
            f"Μένουν <b>{c.eur(runway['leftover_after_full'])}</b> για να την κλείσεις.",
            "warn",
        )
    elif fully == 0:
        first = checks[0]
        c.note(
            f"<b>Το ταμείο δεν καλύπτει ούτε την πρώτη επιταγή.</b> "
            f"Λείπουν <b>{c.eur(first['amount'] - first['covered'])}</b>.",
            "bad",
        )


# ══════════════════════════════════════════════════════════════════════════════
# ΠΡΟΒΛΕΨΗ ΡΕΥΣΤΟΤΗΤΑΣ — τι θα φτάνει όταν λήξει κάθε επιταγή
# ══════════════════════════════════════════════════════════════════════════════
def _sales_detail(ch: dict) -> str:
    """
    Κάτω από τις πωλήσεις μιας επιταγής: ποιες μέρες, και πόσα είναι ήδη
    πραγματικά (φέτος) και πόσα πρόβλεψη (πέρσι).
    """
    if not ch.get("sales_from"):
        return ""
    txt = f"{ch['sales_from']:%d/%m}–{ch['sales_to']:%d/%m}"
    if ch.get("sales_actual"):
        txt += (f" · πραγματικά {c.eur(ch['sales_actual'])}"
                f" + πρόβλεψη {c.eur(ch.get('sales_ly') or 0)}")
    return f"<br><span style='font-size:.72rem;opacity:.85'>{txt}</span>"


def _forecast_display(forecast: dict) -> None:
    """
    Δείχνει πώς εξελίσσεται το ταμείο μπροστά, επιταγή-επιταγή, με βάση τις
    προβλεπόμενες πωλήσεις (περσινές, ίδιες μέρες).
    """
    checks = forecast["checks"]
    if not checks:
        return

    c.spacer(0.8)
    c.section("🔮 Πρόβλεψη ρευστότητας")

    # Πόσες επιταγές είναι πραγματικές και πόσες πρόβλεψη;
    n_real = sum(1 for ch in checks if ch.get("kind") == "check" and not ch.get("estimated"))
    n_est = sum(1 for ch in checks if ch.get("kind") == "check" and ch.get("estimated"))

    # Headline: η γενική εικόνα με μια πρόταση.
    if forecast["all_covered"]:
        last = checks[-1]
        c.note(
            f"<b>Με τον ρυθμό της περσινής χρονιάς, όλες οι επιταγές βγαίνουν.</b> "
            f"Μετά την τελευταία ({last['date']:%d/%m}), προβλέπεται να σου "
            f"μένουν <b>{c.eur(last['balance_after'])}</b>.",
            "ok",
        )
    else:
        gap = forecast["first_gap"]
        c.note(
            f"<b>Με τον ρυθμό της περσινής χρονιάς, στις "
            f"{gap['date']:%d/%m} θα σου λείψουν "
            f"{c.eur(gap['shortfall'])}</b> για να πληρώσεις την επιταγή των "
            f"{c.eur(gap['amount'])}.<br>"
            f"<span style='font-size:.85rem;opacity:.85'>Πρόβλεψη βάσει "
            f"πωλήσεων {forecast['based_on_year']} — όχι εγγύηση. Ένας καλός "
            f"μήνας μπορεί να την καλύψει.</span>",
            "bad",
        )

    # ── ΧΕΙΡΟΤΕΡΟ / ΚΑΛΥΤΕΡΟ ΣΗΜΕΙΟ του ταμείου σε όλο το διάστημα που διάλεξες ──
    worst = min(checks, key=lambda ch: ch["balance_after"])
    best = max(checks, key=lambda ch: ch["balance_after"])
    _extremes(worst, best)

    # Υπόμνημα: εξήγησε πραγματικές vs προβλεπόμενες επιταγές.
    if n_est > 0:
        c.html(
            f"<div style='font-size:.78rem;color:var(--muted);margin:.4rem 0 .2rem'>"
            f"<b>{n_real}</b> πραγματικές επιταγές (σταλμένες) · "
            f"<span style='color:var(--prev)'><b>{n_est}</b> ~προβλεπόμενες (πέρσι)</span> "
            f"ως τις {checks[-1]['date']:%d/%m/%Y}"
            f"</div>"
        )

    # Αναλυτικά: μία γραμμή ανά υποχρέωση, με το τρέχον προβλεπόμενο υπόλοιπο.
    # ΧΡΟΝΟΛΟΓΙΚΑ — από σήμερα (πάνω) προς το τέλος του διαστήματος (κάτω).
    lines = []                       # γραμμές HTML που περιμένουν να γραφτούν
    editable = bool(forecast.get("editable"))

    def flush():
        if lines:
            c.html("<div style='font-size:.85rem'>" + "".join(lines) + "</div>")
            lines.clear()

    c.spacer(0.3)
    for i, ch in enumerate(checks):
        if ch["covered"]:
            dot = "🟢"
            after = f"μένουν {c.eur(ch['balance_after'])}"
            color = "var(--pos)"
        else:
            dot = "🔴"
            after = f"λείπουν {c.eur(ch['shortfall'])}"
            color = "var(--neg)"

        # Επιταγή ή πάγιο; Τα πάγια δείχνουν το όνομά τους, σε άλλο χρώμα.
        is_est = ch.get("estimated", False)
        if ch.get("kind") == "fixed":
            label = (
                f"<span style='color:#7C3AED'>💳 {ch.get('name', 'πάγιο')} "
                f"{c.eur(ch['amount'])}</span>"
            )
        elif is_est:
            # ΠΡΟΒΛΕΠΟΜΕΝΗ επιταγή (περσινή) — ξεθωριασμένη, με «~» και ένδειξη.
            basis = ch.get("basis") or "πέρσι"
            label = (
                f"<span style='color:var(--prev)'>~επιταγή {c.eur(ch['amount'])} "
                f"<br><span style='font-size:.72rem;opacity:.8'>({basis})</span></span>"
            )
        else:
            label = f"επιταγή {c.eur(ch['amount'])}"
        # ✎ Διορθωμένη εκτίμηση / αυτόματα αφαιρεμένη (λογαριασμός που ήρθε νωρίτερα).
        if ch.get("adjusted"):
            was = c.eur(ch.get("orig_amount") or 0)
            label += ("<br><span style='font-size:.72rem;color:var(--muted)'>✎ "
                      + (f"αφαιρέθηκε (ήταν {was})" if not ch["amount"] else f"διορθώθηκε (ήταν {was})")
                      + "</span>")
        if ch.get("auto_skip") or (ch.get("adjusted") and not ch["amount"]):
            label = f"<s style='opacity:.6'>{label}</s>"

        sales_part = (
            f"<span style='color:var(--dim)'>+{c.eur(ch['sales_until'])} πωλήσεις"
            + _sales_detail(ch) + "</span>"
            if ch["sales_until"] > 0 else
            "<span style='color:var(--dim)'>—</span>"
        )

        # Οι προβλεπόμενες γραμμές λίγο πιο διάφανες, να ξεχωρίζουν με μια ματιά.
        row_opacity = "opacity:.72;" if is_est else ""
        # Χειρότερο / καλύτερο σημείο: χρωματιστό φόντο + σήμα (πάντα ευκρινές).
        tag = ""
        if ch is worst:
            row_opacity = "background:rgba(220,38,38,.10);border-left:4px solid var(--neg);padding-left:.5rem;"
            tag = "<span style='font-size:.72rem;font-weight:700;color:var(--neg);white-space:nowrap'>▼ χειρότερο</span>"
        elif ch is best:
            row_opacity = "background:rgba(22,163,74,.10);border-left:4px solid var(--pos);padding-left:.5rem;"
            tag = "<span style='font-size:.72rem;font-weight:700;color:var(--pos);white-space:nowrap'>▲ καλύτερο</span>"

        row = (
            f"<div class='fc-row' style='display:flex;align-items:center;gap:.6rem;padding:.45rem 0;"
            f"border-bottom:1px solid var(--line-soft);{row_opacity}'>"
            f"<span style='font-size:.9rem'>{dot}</span>"
            f"<span style='min-width:64px;font-weight:600'>{ch['date']:%d/%m}</span>"
            f"<span style='min-width:140px'>{label}</span>"
            f"<span class='fc-sales' style='flex:1'>{sales_part}</span>"
            f"<span style='font-weight:700;color:{color}'>{after}</span>{tag}"
            f"</div>"
        )
        # ✎ ΠΑΝΩ ΣΤΗ ΓΡΑΜΜΗ — μόνο στις ΜΗ επιβεβαιωμένες (~) και μόνο στη σελίδα «Πρόβλεψη».
        if editable and is_est and ch.get("adj_key") and not ch.get("auto_skip"):
            flush()
            with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                c.html("<div style='font-size:.85rem'>" + row + "</div>")
                with st.popover("✎", help="Διόρθωση αυτής της εκτίμησης"):
                    _edit_estimate(ch, i)
        else:
            lines.append(row)
    flush()


def _edit_estimate(ch: dict, i: int) -> None:
    """Διόρθωση ΜΙΑΣ εκτίμησης (popover της γραμμής): νέο ποσό · αφαίρεση · αναίρεση."""
    from core.sheets import load_forecast_adj, save_forecast_adj

    key = ch["adj_key"]
    name = "~επιταγή" if ch.get("kind") == "check" else ch.get("name", "πάγιο")
    orig = float(ch.get("orig_amount", ch["amount"]))
    label = f"{ch['date']:%d/%m/%Y} · {name} · {c.eur(orig)}"
    st.markdown(f"**{name}**  \n{ch['date']:%d/%m/%Y} · εκτίμηση {c.eur(orig)}")
    new = st.number_input("Σωστό ποσό (€)", min_value=0.0, step=100.0, format="%.2f",
                          value=float(ch["amount"]), key=f"fc_new_{i}_{key}")
    adj = load_forecast_adj()
    if st.button("Αποθήκευση", key=f"fc_save_{i}_{key}", type="primary", width="stretch"):
        adj[key] = {"amount": float(new), "label": label, "orig": orig}
        save_forecast_adj(adj)
        st.rerun()
    if st.button("Αφαίρεση από την πρόβλεψη", key=f"fc_del_{i}_{key}", width="stretch",
                 help="Π.χ. ο λογαριασμός ήρθε νωρίτερα — δεν μετράει"):
        adj[key] = {"amount": 0.0, "label": label, "orig": orig}
        save_forecast_adj(adj)
        st.rerun()
    if key in adj and st.button("Αναίρεση διόρθωσης", key=f"fc_undo_{i}_{key}", width="stretch"):
        adj.pop(key, None)
        save_forecast_adj(adj)
        st.rerun()


def _extremes(worst: dict, best: dict) -> None:
    """Δύο κάρτες: πού πέφτει πιο χαμηλά και πού ανεβαίνει πιο ψηλά το ταμείο (μετά από
    επιταγή ή πάγιο), μέσα στο διάστημα που διάλεξες στο «Πόσο μπροστά»."""
    def what(ch: dict) -> str:
        if ch.get("kind") == "fixed":
            return f"μετά το {ch.get('name', 'πάγιο')} {c.eur(ch['amount'])}"
        return f"μετά την {'~' if ch.get('estimated') else ''}επιταγή {c.eur(ch['amount'])}"

    def card(title: str, ch: dict, tone: str, bg: str) -> str:
        v = ch["balance_after"]
        col = "var(--neg)" if v < 0 else ("var(--pos)" if tone == "best" else "var(--ink)")
        return (f"<div style='flex:1 1 220px;border:1px solid var(--line);border-left:5px solid "
                f"{'var(--neg)' if tone == 'worst' else 'var(--pos)'};border-radius:10px;padding:.6rem .8rem;"
                f"background:{bg}'>"
                f"<div style='font-size:.75rem;font-weight:700;color:var(--muted);text-transform:uppercase;"
                f"letter-spacing:.04em'>{title}</div>"
                f"<div style='font-size:1.35rem;font-weight:800;color:{col}'>{c.eur(v)}</div>"
                f"<div style='font-size:.8rem;color:var(--muted)'>{ch['date']:%d/%m/%Y} · {what(ch)}</div></div>")

    c.html("<div style='display:flex;gap:.6rem;flex-wrap:wrap;margin:.5rem 0 .3rem'>"
           + card("▼ Χειρότερο σημείο", worst, "worst", "rgba(220,38,38,.07)")
           + card("▲ Καλύτερο σημείο", best, "best", "rgba(22,163,74,.07)")
           + "</div>")


# ══════════════════════════════════════════════════════════════════════════════
def _filters(df: pd.DataFrame, today: date) -> tuple[int, int, bool]:
    # Και η τρέχουσα και η επόμενη χρονιά, ακόμη κι αν δεν έχει έρθει καμία
    # επιταγή τους — εκεί φαίνονται οι προβλεπόμενες.
    years = sorted({d.year for d in as_dates(df["check_date"])} | {today.year, today.year + 1},
                   reverse=True)
    default = years.index(today.year) if today.year in years else 0

    a, b, d = st.columns(3)

    with a:
        year = st.selectbox("Έτος", years, index=default, key="m_year")

    with b:
        month = st.selectbox(
            "Μήνας",
            [0] + list(range(1, 13)),
            format_func=lambda m: "Όλο το έτος" if m == 0 else MONTHS_GR[m - 1],
            index=0,
            key="m_month",
        )

    with d:
        order = st.selectbox("Σειρά", ["Νεότερες πρώτα", "Παλαιότερες πρώτα"], key="m_order")

    return year, month, order.startswith("Παλαι")


# ══════════════════════════════════════════════════════════════════════════════
def _summary(rows: list[dict]) -> None:
    """Τα σύνολα ΠΑΝΩ από τον πίνακα. Πρώτα η απάντηση, μετά τα στοιχεία."""
    total_check = sum(r["amount"] for r in rows)
    total_sales = sum(r["sales"] or 0 for r in rows)
    total_exp = sum(r["expenses"] for r in rows)
    balance = total_sales - total_check - total_exp

    ly_check = sum(r["ly_amount"] or 0 for r in rows if r["ly_amount"])
    ly_sales = sum(r["ly_sales"] or 0 for r in rows if r["ly_sales"])

    c.grid(
        c.scale("Πωλήσεις περιόδου", total_sales, ly_sales or None,
                foot=f"{len(rows)} περίοδοι"),
        c.scale("Επιταγές", total_check, ly_check or None,
                lower_is_better=True,
                foot="Λιγότερο είναι καλύτερα"),
        c.stat("Μένει", balance,
               tone="pos" if balance >= 0 else "neg",
               accent="var(--pos)" if balance >= 0 else "var(--neg)",
               foot=f"Πωλήσεις − επιταγές − έξοδα ({c.eur(total_exp)})" if total_exp
                    else "Πωλήσεις − επιταγές"),
        cols=3,
    )


def _pagia_net(rows: list[dict], year: int, month: int, today: date) -> None:
    """
    ΠΑΓΙΑ ΚΑΙ ΚΑΘΑΡΟ — κάτω από το «Μένει»: τα πάγια λειτουργικά έξοδα του
    διαστήματος (μισθοδοσία, δώρα, ΕΦΚΑ, ΑΑΔΕ, λογιστής, χειροκίνητα όπως ΦΠΑ),
    στον μήνα που ΑΦΟΡΟΥΝ — όπως στη σελίδα «Πάγια». Καθαρό = Μένει − Πάγια.
    Για τρέχον έτος / «Όλο το έτος»: μόνο ως τον τρέχοντα μήνα (όχι μελλοντικά).
    """
    try:
        from core.sheets import load_pagia_all
        dfp = load_pagia_all(today)
    except Exception:
        return
    if dfp.empty:
        return
    refs = dfp["ref"].astype(str)
    if month:
        sub = dfp[refs == f"{year:04d}-{month:02d}"]
    else:
        upto = f"{year:04d}-12" if year < today.year else f"{year:04d}-{today.month:02d}"
        sub = dfp[refs.str.startswith(f"{year:04d}-") & (refs <= upto)]
    balance = (sum(r["sales"] or 0 for r in rows) - sum(r["amount"] for r in rows)
               - sum(r["expenses"] for r in rows))
    total = float(sub["amount"].sum()) if not sub.empty else 0.0
    by_kind = sub.groupby("kind")["amount"].sum().sort_values(ascending=False) if not sub.empty else []
    parts = " · ".join(f"{k} {c.eur(float(v))}" for k, v in list(by_kind.items())[:6]) if total else ""
    pending = ""
    if month and (year, month) >= ((today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)):
        miss = [k for k in ("Μισθοδοσία", "ΕΦΚΑ/ΤΕΚΑ") if sub.empty or k not in set(sub["kind"])]
        if miss:
            pending = f"Δεν έχουν έρθει ακόμη: {', '.join(miss)}"
    net = balance - total
    c.grid(
        c.stat("Πάγια", total,
               foot=(parts or "Κανένα πάγιο για το διάστημα") + (f" · {pending}" if pending else "")),
        c.stat("Καθαρό", net,
               tone="pos" if net >= 0 else "neg",
               accent="var(--pos)" if net >= 0 else "var(--neg)",
               foot="Μένει − πάγια" + (" (λείπουν ακόμη πάγια του μήνα)" if pending else "")),
        cols=2,
    )


# ══════════════════════════════════════════════════════════════════════════════
def _editor(rows: list[dict], df_t: pd.DataFrame, today: date, sent_until: date | None) -> None:
    """
    Ο πίνακας ανά περίοδο. Συμπληρώνεις: αριθμό επιταγής, voucher (ο κωδικός όταν
    στέλνεις το πακέτο) και ημερομηνία αποστολής.

    Σταλμένες = έως και την πιο πρόσφατη επιταγή με voucher (last_sent_check).
    """
    c.section("Ανά περίοδο")

    ahead = upcoming_checks(df_t, today)
    sent = sum(1 for ch in ahead if sent_until and ch["date"] <= sent_until)
    st.caption(
        f"Επόμενες επιταγές — **Σταλμένες: {sent} · Απομένουν: {len(ahead) - sent}**. "
        "Γράψε το voucher στην τελευταία επιταγή του πακέτου — "
        "οι προηγούμενες μετράνε αυτόματα ως σταλμένες."
    )

    table = pd.DataFrame([
        {
            "Ημ. επιταγής":      f"{r['check_date']:%d/%m/%Y}",
            "Περίοδος":          _period_label(r),
            # Τα ποσά μπαίνουν ΗΔΗ μορφοποιημένα (βλ. «ΜΟΡΦΗ ΠΟΣΩΝ» παρακάτω).
            "Επιταγή":           c.eur(r["amount"]),
            "Πωλήσεις περιόδου": c.eur(r["sales"]),
            "Μένει":             c.eur(r["balance"]),
            "Αρ. επιταγής":      r["check_number"],
            "Voucher":           r["voucher"],
            "Ημερομηνία":        r["sent_date"],
        }
        for r in rows
    ])

    money = st.column_config.TextColumn(disabled=True)

    # ── ΣΤΑΛΜΕΝΕΣ vs ΜΗ ΣΤΑΛΜΕΝΕΣ ──
    #
    # Ξεχωρίζουν μόνο με το χρώμα των γραμμάτων: σκούρα οι σταλμένες, απαλό γκρι
    # οι υπόλοιπες. ΟΧΙ έντονο φόντο — τα γράμματα πρέπει να διαβάζονται άνετα
    # στο κινητό. Το γκρι έχει αρκετή αντίθεση πάνω στο ανοιχτό φόντο.
    #
    # ΠΡΟΣΟΧΗ: το Streamlit εφαρμόζει Styler ΜΟΝΟ σε μη-επεξεργάσιμες στήλες.
    # Άρα «Αρ. επιταγής», «Voucher» και «Ημερομηνία» μένουν λευκές — που βολεύει:
    # ξεχωρίζουν αμέσως ως τα πεδία που συμπληρώνεις εσύ.
    SENT = "background-color: #F7F8FA; color: #0F172A"
    UNSENT = "background-color: #F7F8FA; color: #7A8496"
    read_only = [col for col in ("Ημ. επιταγής", "Περίοδος", "Επιταγή", "Πωλήσεις περιόδου",
                                 "Μένει") if col in table.columns]

    css = pd.DataFrame("", index=table.index, columns=table.columns)
    for i, r in enumerate(rows):
        cd = r["check_date"].date() if hasattr(r["check_date"], "date") else r["check_date"]
        css.loc[i, read_only] = SENT if sent_until and cd <= sent_until else UNSENT

    # ── ΜΟΡΦΗ ΠΟΣΩΝ ──
    #
    # ΓΙΑΤΙ ΕΒΓΑΙΝΕ «None» και «81584.88 €»: το format="%.2f €" του Streamlit
    # δεν βάζει διαχωριστικό χιλιάδων, και τα κενά (μέλλουσες περίοδοι) ο Styler
    # τα γράφει «None». Άρα τα ποσά μπαίνουν στον πίνακα ΗΔΗ ως κείμενο με
    # ελληνική μορφή (c.eur → «81.584,88 €», κενό → «—»). Είναι στήλες μόνο για
    # ανάγνωση, οπότε η αποθήκευση των πεδίων σου δεν επηρεάζεται.
    styled = table.style.apply(lambda _: css, axis=None)

    st.data_editor(
        styled,
        key=EDITOR_KEY,
        width="stretch",
        hide_index=True,
        column_order=COLS,
        row_height=42,
        column_config={
            "Ημ. επιταγής":      st.column_config.TextColumn(disabled=True, width="small"),
            "Περίοδος":          st.column_config.TextColumn(disabled=True),
            "Επιταγή":           money,
            "Πωλήσεις περιόδου": money,
            "Μένει":             money,
            "Αρ. επιταγής": st.column_config.TextColumn(
                help="Ο αριθμός της επιταγής, όπως τον γράφεις στο μπλοκ",
                width="small",
            ),
            "Voucher": st.column_config.TextColumn(
                help="Ο κωδικός voucher, όταν στέλνεις το πακέτο",
                width="small",
            ),
            # Κείμενο και όχι DateColumn: η DateColumn ζωγραφίζει «None» σε κάθε
            # κενό κελί και δεν αλλάζει. ΟΧΙ validate= εδώ: με αυτό, οι αλλαγές
            # ΟΛΟΥ του πίνακα δεν έφταναν στον server (χανόταν και το voucher).
            "Ημερομηνία": st.column_config.TextColumn(
                help="Πότε έστειλες το πακέτο, π.χ. 02/11/2026",
                width="small",
            ),
        },
    )


def _period_label(r: dict) -> str:
    """Αν το Excel δεν έδωσε περίοδο, τη βγάζουμε από τον κανόνα (εβδομάδα ή δεκαήμερο)."""
    p = r["period"]
    if p and p.lower() != "nan":
        return p
    start, end = purchase_period(r["check_date"])
    return f"{start:%d/%m} – {end:%d/%m}"


# ══════════════════════════════════════════════════════════════════════════════
def _flush(rows: list[dict]) -> dict:
    """
    Γράφει στο Sheet ό,τι πείραξε ο χρήστης.

    → {ημερομηνία επιταγής → voucher} όσων voucher γράφτηκαν τώρα, για να
      χρωματιστούν αμέσως (το df_t φορτώθηκε πριν την αποθήκευση).

    Το data_editor αφήνει στο session_state:
        {"edited_rows": {3: {"Έξοδα": "1250"}}, "added_rows": [], "deleted_rows": []}

    Μας λέει ρητά ποια γραμμή και ποια στήλη. Καμία μαντεψιά, κανένας βρόχος.
    """
    state = st.session_state.get(EDITOR_KEY)
    if not isinstance(state, dict):
        return {}

    edits = state.get("edited_rows") or {}
    if not edits:
        return {}

    saved, failed = 0, []
    fresh = {}

    for idx, changes in edits.items():
        i = int(idx)
        if i >= len(rows):
            continue

        sheet_row = rows[i]["_row"]
        if not sheet_row:
            continue

        for col, value in changes.items():
            field = EDITABLE.get(col)
            if not field:
                continue

            text = str(value or "")

            if update_timologiseis_field(sheet_row, field, text):
                saved += 1
                if field == "voucher":
                    cd = rows[i]["check_date"]
                    fresh[cd.date() if hasattr(cd, "date") else cd] = text.strip()
            else:
                failed.append(str(sheet_row))

    # ΠΑΝΤΑ καθαρίζουμε — αλλιώς η ίδια αλλαγή ξαναγράφεται σε κάθε rerun.
    state["edited_rows"] = {}

    if saved:
        c.note(f"Αποθηκεύτηκαν {saved} αλλαγές.", "ok")
    if failed:
        c.note(f"Δεν αποθηκεύτηκαν οι γραμμές {', '.join(failed)}. Δοκίμασε ξανά.", "bad")

    return fresh
