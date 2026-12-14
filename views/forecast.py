"""
views/forecast.py — Πρόβλεψη ρευστότητας (δική της σελίδα).

Ήταν μέσα στη σελίδα «Μήνας»· τώρα είναι ξεχωριστή κύρια καρτέλα.

Δείχνει: το διαθέσιμο ταμείο, τα πάγια έξοδα (επεξεργάσιμα), και την πρόβλεψη
ρευστότητας από σήμερα για 1/2/3/12 μήνες — με πραγματικές επιταγές όπου
υπάρχουν, περσινές για πρόβλεψη όπου λείπουν.

Οι βοηθητικές συναρτήσεις (ταμείο, πάγια, εμφάνιση) ζουν στο month.py και τις
επαναχρησιμοποιούμε εδώ — μία πηγή αλήθειας, χωρίς διπλό κώδικα.
"""

from __future__ import annotations

import calendar
from datetime import date

import pandas as pd
import streamlit as st

from core.metrics import cash_forecast
from core.sheets import load_agores, load_invoices, load_pagia, load_setting, save_setting
from ui import components as c

# Πόσο μπροστά δείχνει η πρόβλεψη. Μετράει ΑΠΟ ΣΗΜΕΡΑ και περνάει κανονικά
# στη νέα χρονιά (παλιά σταματούσε καρφωτά στις 31/12).
HORIZONS = {"1 μήνας": 1, "2 μήνες": 2, "3 μήνες": 3, "12 μήνες": 12}
DEFAULT_HORIZON = "3 μήνες"
HORIZON_SETTING = "forecast_horizon"


def _add_months(d: date, k: int) -> date:
    """d + k μήνες (31/01 + 1 → 28/02)."""
    y, m = divmod(d.month - 1 + k, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _horizon(today: date) -> date:
    """Η επιλογή «1/2/3/12 μήνες» → ως ποια μέρα. Θυμάται την τελευταία."""
    saved = load_setting(HORIZON_SETTING, DEFAULT_HORIZON)
    if saved not in HORIZONS:
        saved = DEFAULT_HORIZON
    picked = st.segmented_control(
        "Πόσο μπροστά", list(HORIZONS), default=saved, key="forecast_horizon",
    ) or saved
    if picked != saved:
        save_setting(HORIZON_SETTING, picked)
    until = _add_months(today, HORIZONS[picked])
    st.caption(f"Από σήμερα ως **{until:%d/%m/%Y}**.")
    return until

# Επαναχρήση των εργαλείων της σελίδας «Μήνας».
from views.month import _cash_input, _fixed_expenses_input, _forecast_display


def render(df_t: pd.DataFrame, df_s: pd.DataFrame, today: date) -> None:
    if df_t.empty:
        c.empty(
            "Δεν υπάρχουν τιμολογήσεις ακόμη",
            "Η πρόβλεψη χρειάζεται επιταγές για να δουλέψει."
        )
        return

    c.html(
        '<div class="page-note">Πρόβλεψη ρευστότητας — από σήμερα και μπροστά, '
        'με βάση τις περσινές πωλήσεις και επιταγές.</div>'
    )

    # Ταμείο + πάγια έξοδα (τα ίδια εργαλεία με τη σελίδα Μήνας).
    cash = _cash_input(key="forecast")
    fixed = _fixed_expenses_input()
    if not load_pagia().empty:
        st.caption("Μισθοδοσία, ΕΦΚΑ/ΤΕΚΑ και ΑΑΔΕ έρχονται πλέον **αυτόματα** από τα email "
                   "του λογιστή (σελίδα «Πάγια») — τα αντίστοιχα χειροκίνητα πάγια δεν μετράνε.")

    # Η πρόβλεψη, ως το διάστημα που διάλεξες.
    until = _horizon(today)
    adj = _load_adj()
    forecast = cash_forecast(df_t, df_s, today, cash, fixed=fixed, until=until,
                             df_agores=load_agores(), df_invoices=load_invoices(),
                             df_pagia=_pagia_for_forecast(today), adjust=adj)
    forecast["editable"] = True             # ✎ πάνω στις ~γραμμές
    _forecast_display(forecast)
    _adjust_list(adj)


def _load_adj() -> dict:
    try:
        from core.sheets import load_forecast_adj
        return load_forecast_adj()
    except Exception:
        return {}


def _adjust_list(adj: dict) -> None:
    """Όλες οι ✎ διορθώσεις εκτιμήσεων σε ένα σημείο, με «Αναίρεση» (η διόρθωση
    γίνεται με το ✎ ΠΑΝΩ στη γραμμή της πρόβλεψης)."""
    from core.sheets import save_forecast_adj
    if not adj:
        st.caption("✎ = διόρθωση ή αφαίρεση μιας εκτίμησης (~), πάνω στη γραμμή της. "
                   "Οι επιβεβαιωμένες δεν αλλάζουν.")
        return
    with st.expander(f"✎ Διορθωμένες εκτιμήσεις ({len(adj)})"):
        for k_, v in sorted(adj.items(), key=lambda kv: kv[1].get("label", "")):
            x, y = st.columns([4, 1.2], vertical_alignment="center")
            now = "αφαιρέθηκε" if not v.get("amount") else c.eur(float(v["amount"]))
            x.markdown(f"✎ {v.get('label', k_)} → **{now}**")
            if y.button("Αναίρεση", key=f"fc_adj_undo_{k_}", width="stretch"):
                adj.pop(k_, None)
                save_forecast_adj(adj)
                st.rerun()


def _pagia_for_forecast(today):
    """Πάγια χωρίς τα προπληρωμένα και χωρίς εκτιμήσεις για παρόχους σε παύση."""
    try:
        from core.sheets import load_pagia_forecast
        return load_pagia_forecast(today)
    except Exception:
        return load_pagia()
