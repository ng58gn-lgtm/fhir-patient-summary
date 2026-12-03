#!/usr/bin/env python3
"""
FHIR Patient Clinical Summary
=====================================
Queries the HAPI FHIR R4 public test server and generates
an HTML patient summary report with:
  - Demographics
  - Conditions / Diagnoses
  - Observations with abnormal value detection
  - Observation trend charts (Chart.js)
  - Medication list
  - Encounter history
  - CSV export (--csv flag)

Usage:
    python fhir_patient_summary.py              # interactive mode
    python fhir_patient_summary.py <patient_id> # direct ID mode

Requirements:
    pip install requests

Author: Goran Nikic
Source: HAPI FHIR R4 Test Server (hapi.fhir.org)
"""

import requests
import sys
import json
import csv
import os
from datetime import datetime
from collections import defaultdict

BASE_URL = "https://hapi.fhir.org/baseR4"
HEADERS  = {"Accept": "application/fhir+json"}

# ── Normal ranges for common LOINC codes ──────────────────────────────────
# Format: loinc_code: (low, high, unit_hint)
NORMAL_RANGES = {
    "8480-6":  (90,  130,  "mmHg"),   # Systolic BP
    "8462-4":  (60,  80,   "mmHg"),   # Diastolic BP
    "8867-4":  (60,  100,  "/min"),   # Heart rate
    "9279-1":  (12,  20,   "/min"),   # Respiratory rate
    "8310-5":  (36.1,37.2, "°C"),     # Body temperature
    "2093-3":  (0,   200,  "mg/dL"),  # Total cholesterol
    "2339-0":  (70,  99,   "mg/dL"),  # Blood glucose (fasting)
    "39156-5": (18.5,24.9, "kg/m2"),  # BMI
    "2160-0":  (0.6, 1.2,  "mg/dL"),  # Creatinine
    "718-7":   (12,  17,   "g/dL"),   # Hemoglobin
}


# ── API helpers ───────────────────────────────────────────────────────────

def get_resource(path, params=None):
    params = dict(params or {})
    params["_format"] = "json"
    r = requests.get(f"{BASE_URL}/{path}", headers=HEADERS,
                     params=params, timeout=20)
    r.raise_for_status()
    return r.json()

def get_patient(pid):       return get_resource(f"Patient/{pid}")
def get_conditions(pid):    return [e["resource"] for e in get_resource("Condition",        {"patient": pid, "_count": 50}).get("entry", [])]
def get_observations(pid):  return [e["resource"] for e in get_resource("Observation",      {"patient": pid, "_count": 50, "_sort": "date"}).get("entry", [])]
def get_medications(pid):   return [e["resource"] for e in get_resource("MedicationRequest",{"patient": pid, "_count": 25}).get("entry", [])]
def get_encounters(pid):    return [e["resource"] for e in get_resource("Encounter",        {"patient": pid, "_count": 20, "_sort": "-date"}).get("entry", [])]

def search_patients(query):
    data = get_resource("Patient", {"name": query, "_count": 10})
    return [(e["resource"]["id"], parse_name(e["resource"])) for e in data.get("entry", [])]


# ── Parsers ───────────────────────────────────────────────────────────────

def parse_name(p):
    names = p.get("name", [])
    if not names: return "Unknown"
    n = names[0]
    if "text" in n: return n["text"]
    return ((" ".join(n.get("given", []))) + " " + n.get("family","")).strip() or "Unknown"

def fmt_date(s):
    if not s: return "—"
    try:    return datetime.fromisoformat(s[:10]).strftime("%d.%m.%Y")
    except: return s[:10]

def get_loinc(obs):
    for c in obs.get("code", {}).get("coding", []):
        if c.get("system","").endswith("loinc.org"):
            return c.get("code","")
    return ""

def parse_obs_value(obs):
    """Return (numeric_value_or_None, display_string, unit)."""
    if "valueQuantity" in obs:
        vq = obs["valueQuantity"]
        v  = vq.get("value")
        u  = vq.get("unit","")
        return v, f"{v} {u}".strip(), u
    if "valueString" in obs:
        return None, obs["valueString"], ""
    if "valueCodeableConcept" in obs:
        t = obs["valueCodeableConcept"]
        return None, t.get("text") or t.get("coding",[{}])[0].get("display","—"), ""
    if "component" in obs:
        parts, nums = [], []
        for comp in obs["component"]:
            cd = comp.get("code",{})
            loinc = ""
            for c in cd.get("coding",[]):
                if c.get("system","").endswith("loinc.org"): loinc = c.get("code","")
            name = cd.get("text") or cd.get("coding",[{}])[0].get("display","")
            if "valueQuantity" in comp:
                vq = comp["valueQuantity"]
                v  = vq.get("value")
                u  = vq.get("unit","")
                parts.append(f"{name}: {v} {u}")
                nums.append((loinc, v))
        return nums, " | ".join(parts), ""
    return None, "—", ""

def check_abnormal(loinc, value):
    """Return 'high', 'low', or '' based on normal ranges."""
    if loinc not in NORMAL_RANGES or value is None: return ""
    lo, hi, _ = NORMAL_RANGES[loinc]
    if value > hi: return "high"
    if value < lo: return "low"
    return ""

def parse_condition(c):
    code    = c.get("code",{})
    display = code.get("text") or code.get("coding",[{}])[0].get("display","Unknown")
    onset   = fmt_date(c.get("onsetDateTime",""))
    status  = c.get("clinicalStatus",{}).get("coding",[{}])[0].get("code","unknown")
    return {"display": display, "onset": onset, "status": status}

def parse_medication(m):
    mc      = m.get("medicationCodeableConcept",{})
    display = mc.get("text") or mc.get("coding",[{}])[0].get("display","Unknown")
    return {"display": display,
            "status":  m.get("status","unknown"),
            "authored":fmt_date(m.get("authoredOn",""))}

def parse_encounter(e):
    type_list = e.get("type",[])
    etype     = "—"
    if type_list:
        etype = (type_list[0].get("text") or
                 type_list[0].get("coding",[{}])[0].get("display","—"))
    period = e.get("period",{})
    start  = fmt_date(period.get("start",""))
    status = e.get("status","unknown")
    cls    = e.get("class",{}).get("display") or e.get("class",{}).get("code","")
    return {"type": etype, "date": start, "status": status, "class": cls}


# ── Chart data builder ────────────────────────────────────────────────────

def build_chart_data(observations):
    """Group numeric observations by display name for charting."""
    series = defaultdict(list)   # name -> list of (date_str, value)

    for obs in observations:
        loinc   = get_loinc(obs)
        code    = obs.get("code",{})
        display = (code.get("text") or
                   code.get("coding",[{}])[0].get("display","Unknown"))
        date_raw = obs.get("effectiveDateTime") or obs.get("issued","")
        if not date_raw: continue
        date_str = date_raw[:10]

        num, _, _ = parse_obs_value(obs)

        # Simple numeric
        if isinstance(num, (int, float)):
            series[display].append((date_str, num))
        # Component (e.g. blood pressure) — chart each component separately
        elif isinstance(num, list):
            for comp_loinc, comp_val in num:
                comp_name_map = {"8480-6": "Systolic BP", "8462-4": "Diastolic BP"}
                cname = comp_name_map.get(comp_loinc, f"Component {comp_loinc}")
                if comp_val is not None:
                    series[cname].append((date_str, comp_val))

    # Keep only series with ≥2 data points
    return {k: sorted(v, key=lambda x: x[0]) for k, v in series.items() if len(v) >= 2}


# ── HTML generation ───────────────────────────────────────────────────────

CHART_COLORS = [
    "#2c5282","#276749","#975a16","#c53030","#553c9a",
    "#2b6cb0","#2f855a","#b7791f","#9b2c2c","#44337a",
]

def status_badge(status, active_color="#276749", active_bg="#f0fff4"):
    color = active_color if status == "active" else "#718096"
    bg    = active_bg    if status == "active" else "#f7fafc"
    return (f'<span style="color:{color};background:{bg};padding:2px 10px;'
            f'border-radius:10px;font-size:0.76rem;font-weight:700">{status}</span>')

def abnormal_badge(flag):
    if flag == "high":
        return '<span style="color:#c53030;background:#fff5f5;padding:2px 8px;border-radius:8px;font-size:0.72rem;font-weight:700;margin-left:6px">▲ HIGH</span>'
    if flag == "low":
        return '<span style="color:#2b6cb0;background:#ebf8ff;padding:2px 8px;border-radius:8px;font-size:0.72rem;font-weight:700;margin-left:6px">▼ LOW</span>'
    return ""

def generate_html(patient, conditions, observations, medications, encounters):
    name       = parse_name(patient)
    dob        = fmt_date(patient.get("birthDate",""))
    gender     = patient.get("gender","unknown").capitalize()
    patient_id = patient.get("id","")
    gen_time   = datetime.now().strftime("%d.%m.%Y %H:%M")

    # ── Conditions data for JS (filter tabs: All / Active / Resolved)
    cond_data    = []
    active_count = 0
    for c in [parse_condition(x) for x in conditions]:
        cond_data.append({"display": c["display"], "onset": c["onset"], "status": c["status"]})
        if c["status"].lower() in ("active", "recurrence", "relapse"):
            active_count += 1

    # ── Observations data for JS (date-grouped view) + abnormal list
    obs_data      = []
    abnormal_list = []
    last_obs_date = ""
    for obs in reversed(observations):   # most recent first
        loinc    = get_loinc(obs)
        code     = obs.get("code", {})
        display  = (code.get("text") or
                    code.get("coding", [{}])[0].get("display", "Unknown"))
        date_str = fmt_date(obs.get("effectiveDateTime") or obs.get("issued", ""))
        if not last_obs_date and date_str:
            last_obs_date = date_str
        num, val_str, _ = parse_obs_value(obs)

        flag = ""
        if isinstance(num, (int, float)):
            flag = check_abnormal(loinc, num)
        elif isinstance(num, list):
            for comp_loinc, comp_val in num:
                f = check_abnormal(comp_loinc, comp_val)
                if f: flag = f; break

        if flag:
            lo = hi = None
            if loinc in NORMAL_RANGES:
                lo, hi, unit_hint = NORMAL_RANGES[loinc]
            abnormal_list.append({
                "name": display, "value": val_str, "flag": flag,
                "date": date_str,
                "range": f"{lo}–{hi}" if lo is not None else "see reference"
            })

        obs_data.append({"name": display, "value": val_str, "flag": flag, "date": date_str})

    # ── Medication rows (data-col attrs for search)
    med_rows = ""
    for m in [parse_medication(x) for x in medications]:
        med_rows += (f'<tr data-row><td data-col="0">{m["display"]}</td>'
                     f'<td data-col="1">{m["authored"]}</td>'
                     f'<td data-col="2">{m["status"]}</td></tr>')
    if not med_rows:
        med_rows = '<tr><td colspan="3" class="empty">No medications found</td></tr>'

    # ── Encounter rows (data-col attrs for search)
    enc_rows = ""
    for e in [parse_encounter(x) for x in encounters]:
        enc_rows += (f'<tr data-row><td data-col="0">{e["date"]}</td>'
                     f'<td data-col="1">{e["type"]}</td>'
                     f'<td data-col="2">{e["class"]}</td>'
                     f'<td data-col="3">{e["status"]}</td></tr>')
    if not enc_rows:
        enc_rows = '<tr><td colspan="4" class="empty">No encounters found</td></tr>'

    # ── Chart data
    chart_data    = build_chart_data(observations)
    chart_js_str  = json.dumps(chart_data)
    abnormal_js   = json.dumps(abnormal_list)
    cond_js       = json.dumps(cond_data)
    obs_js        = json.dumps(obs_data)
    num_abnormal  = len(abnormal_list)

    warn_pill = ""
    if num_abnormal:
        label = f"⚠ {num_abnormal} abnormal value{'s' if num_abnormal!=1 else ''}"
        warn_pill = f'<div class="warn-pill" id="warnPill" onclick="toggleAbnPanel()" title="Click to see details" style="cursor:pointer">{label} ▾</div>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Patient Summary – {name}</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{font-family:Arial,sans-serif;background:#f0f4f8;color:#1a2b4a}}
  .header{{background:#1a2b4a;color:white;padding:18px 32px}}
  .header h1{{font-size:1.25rem;margin-bottom:3px}}
  .header .meta{{font-size:.78rem;opacity:.6}}

  /* ── Banner ── */
  .banner-wrap{{max-width:1060px;margin:24px auto 0;padding:0 16px}}
  .banner{{background:white;border-radius:10px 10px 0 0;padding:20px 32px 18px;
           box-shadow:0 2px 8px rgba(0,0,0,.07);display:flex;flex-direction:column;gap:14px}}
  .banner-top{{display:flex;align-items:center;justify-content:space-between}}
  .banner-name .lbl{{font-size:.68rem;text-transform:uppercase;letter-spacing:.06em;color:#aaa;margin-bottom:3px}}
  .banner-name .big-name{{font-size:1.4rem;font-weight:700;line-height:1.2}}
  .banner-pills{{display:flex;gap:8px;align-items:center}}
  .banner-stats{{display:flex;border-top:1px solid #f0f4f8;padding-top:14px}}
  .stat{{display:flex;flex-direction:column;align-items:center;text-align:center;
         flex:1;border-right:1px solid #f0f4f8;padding:0 8px}}
  .stat:last-child{{border-right:none}}
  .stat-val{{font-size:1.25rem;font-weight:700;line-height:1;color:#1a2b4a}}
  .stat-lbl{{font-size:.63rem;text-transform:uppercase;letter-spacing:.06em;color:#aaa;margin-top:5px}}
  .id-pill{{background:#ebf8ff;color:#2b6cb0;padding:4px 12px;border-radius:16px;
            font-size:.72rem;font-weight:700;white-space:nowrap}}
  .warn-pill{{background:#fff5f5;color:#c53030;padding:4px 12px;border-radius:16px;
              font-size:.72rem;font-weight:700;cursor:pointer;white-space:nowrap;
              transition:background .15s}}
  .warn-pill:hover{{background:#fed7d7}}

  /* ── Abnormal panel ── */
  .abn-panel{{display:none;background:#fff8f8;border:1px solid #fed7d7;border-top:none;
              border-radius:0 0 10px 10px;padding:16px 32px;
              box-shadow:0 4px 8px rgba(0,0,0,.07)}}
  .abn-panel.open{{display:block}}
  .abn-panel h3{{font-size:.78rem;color:#c53030;margin-bottom:10px;text-transform:uppercase;letter-spacing:.05em}}
  .abn-item{{display:flex;gap:12px;align-items:center;padding:7px 0;border-bottom:1px solid #ffe0e0;font-size:.86rem}}
  .abn-item:last-child{{border-bottom:none}}
  .abn-name{{flex:1;font-weight:600}}
  .abn-range{{font-size:.74rem;color:#999}}
  .abn-date{{font-size:.74rem;color:#aaa;margin-left:auto}}

  /* ── Layout ── */
  .container{{max-width:1060px;margin:20px auto 48px;padding:0 16px;display:flex;flex-direction:column;gap:18px}}

  /* ── Sections ── */
  .section{{background:white;border-radius:10px;box-shadow:0 2px 8px rgba(0,0,0,.07);overflow:hidden}}
  .sec-header{{display:flex;align-items:center;justify-content:space-between;
               padding:14px 24px;cursor:pointer;user-select:none;border-bottom:2px solid #ebf4ff}}
  .sec-header:hover{{background:#f7fafc}}
  .sec-header h2{{font-size:.93rem;color:#2c5282;margin:0}}
  .sec-toggle{{font-size:1rem;color:#2c5282;transition:transform .2s}}
  .sec-toggle.collapsed{{transform:rotate(-90deg)}}
  .sec-body{{transition:all .2s}}
  .sec-body.collapsed{{display:none}}

  /* ── Tables ── */
  table{{width:100%;border-collapse:collapse}}
  th{{text-align:left;font-size:.7rem;text-transform:uppercase;letter-spacing:.04em;
      color:#aaa;padding:10px 10px 6px;border-bottom:1px solid #e2e8f0}}
  td{{padding:9px 10px;font-size:.87rem;border-bottom:1px solid #f0f4f8;vertical-align:middle}}
  tr:last-child td{{border-bottom:none}}
  tr[data-row]:hover td{{background:#f7fafc}}
  td.empty{{color:#bbb;text-align:center;padding:20px}}

  /* ── Search bar ── */
  .search-bar{{display:flex;gap:8px;align-items:center;padding:10px 24px;
               border-bottom:1px solid #f0f4f8;background:#fafcff}}
  .search-bar select{{padding:5px 8px;border:1px solid #e2e8f0;border-radius:6px;
                      font-size:.8rem;color:#2c5282;background:white;cursor:pointer}}
  .search-bar input{{flex:1;padding:5px 10px;border:1px solid #e2e8f0;border-radius:6px;
                     font-size:.85rem;outline:none}}
  .search-bar input:focus{{border-color:#bee3f8;box-shadow:0 0 0 2px #ebf8ff}}
  .search-bar .search-icon{{color:#aaa;font-size:.9rem}}

  /* ── Condition tabs ── */
  .cond-toolbar{{display:flex;gap:6px;align-items:center;padding:10px 24px 0}}
  .cond-tab{{padding:4px 14px;border-radius:16px;border:1px solid #e2e8f0;
             font-size:.78rem;font-weight:600;cursor:pointer;background:white;color:#718096}}
  .cond-tab.active{{background:#2c5282;color:white;border-color:#2c5282}}
  .cond-tab:hover:not(.active){{background:#ebf4ff;border-color:#bee3f8}}

  /* ── Obs toolbar ── */
  .obs-toolbar{{display:flex;gap:8px;align-items:center;padding:10px 24px;
                border-bottom:1px solid #f0f4f8;background:#fafcff;flex-wrap:wrap}}
  .vtab{{padding:4px 12px;border-radius:16px;border:1px solid #e2e8f0;
         font-size:.78rem;font-weight:600;cursor:pointer;background:white;color:#718096}}
  .vtab.active{{background:#2c5282;color:white;border-color:#2c5282}}
  .vtab:hover:not(.active){{background:#ebf4ff;border-color:#bee3f8}}
  .expand-btn{{padding:4px 12px;border-radius:16px;border:1px solid #e2e8f0;
               font-size:.78rem;cursor:pointer;background:white;color:#718096;margin-left:4px}}
  .expand-btn:hover{{background:#f0f4f8}}
  .obs-toolbar select{{padding:4px 8px;border:1px solid #e2e8f0;border-radius:6px;
                       font-size:.78rem;color:#2c5282;background:white}}
  .obs-toolbar input{{padding:4px 10px;border:1px solid #e2e8f0;border-radius:6px;
                      font-size:.82rem;width:160px;outline:none}}
  .obs-toolbar input:focus{{border-color:#bee3f8;box-shadow:0 0 0 2px #ebf8ff}}

  /* ── Obs date groups ── */
  .obs-group{{border-bottom:1px solid #f0f4f8}}
  .obs-group:last-child{{border-bottom:none}}
  .obs-group-hdr{{display:flex;align-items:center;gap:10px;padding:8px 10px;
                  cursor:pointer;background:#fafcff;font-size:.84rem;font-weight:600;
                  color:#2c5282;user-select:none}}
  .obs-group-hdr:hover{{background:#ebf4ff}}
  .obs-group-cnt{{font-size:.74rem;color:#999;font-weight:400}}
  .obs-group-chev{{margin-left:auto;font-size:.88rem;transition:transform .15s;color:#2c5282}}
  .obs-group-chev.collapsed{{transform:rotate(-90deg)}}
  .obs-group-body{{display:table;width:100%}}
  .obs-group-body.collapsed{{display:none}}

  /* ── Charts ── */
  .charts-grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:16px;padding:16px 24px}}
  .chart-box{{background:#fafcff;border:1px solid #e2eaf5;border-radius:8px;padding:14px}}
  .chart-box h4{{font-size:.8rem;color:#2c5282;margin-bottom:10px;font-weight:700}}
  .footer{{text-align:center;font-size:.72rem;color:#bbb;padding:16px;margin-bottom:70px}}

  /* ── Add-to-build button in section headers ── */
  .sec-btns{{display:flex;gap:6px;align-items:center;margin-left:auto;margin-right:10px;flex-shrink:0}}
  .add-build-btn{{padding:3px 10px;border-radius:12px;border:1px solid #e2e8f0;font-size:.72rem;
                  font-weight:600;cursor:pointer;background:white;color:#2c5282}}
  .add-build-btn:hover{{background:#ebf4ff;border-color:#bee3f8}}
  .add-build-btn.added{{background:#f0fff4;border-color:#9ae6b4;color:#276749}}
  .add-build-btn.warn{{background:#fffbf0;border-color:#fbd38d;color:#c05621}}
  .remove-build-btn{{display:none;padding:3px 10px;border-radius:12px;border:1px solid #fed7d7;
                     font-size:.72rem;font-weight:600;cursor:pointer;background:#fff5f5;color:#c53030}}
  .remove-build-btn:hover{{background:#fed7d7}}

  /* ── Export FAB ── */
  .export-fab{{position:fixed;bottom:28px;right:28px;background:#2c5282;color:white;
               border:none;padding:12px 22px;border-radius:28px;cursor:pointer;
               box-shadow:0 4px 16px rgba(0,0,0,.25);font-size:.88rem;font-weight:700;
               z-index:900;display:flex;align-items:center;gap:8px;transition:background .15s}}
  .export-fab:hover{{background:#1a365d}}

  /* ── Export overlay + panel ── */
  .exp-overlay{{display:none;position:fixed;inset:0;background:rgba(0,0,0,.35);z-index:1000;
                align-items:flex-end;justify-content:flex-end}}
  .exp-overlay.open{{display:flex}}
  .exp-panel{{background:white;width:420px;max-height:82vh;border-radius:16px 0 0 0;
              box-shadow:-4px -4px 24px rgba(0,0,0,.12);display:flex;flex-direction:column;
              overflow:hidden}}
  .exp-head{{display:flex;align-items:center;justify-content:space-between;
             padding:16px 20px;border-bottom:1px solid #f0f4f8}}
  .exp-head h3{{font-size:.95rem;color:#1a2b4a;font-weight:700}}
  .exp-head button{{background:none;border:none;font-size:1.1rem;cursor:pointer;color:#999;padding:0}}
  .exp-tabs{{display:flex;border-bottom:1px solid #f0f4f8}}
  .exp-tab{{flex:1;padding:10px;border:none;background:none;font-size:.82rem;font-weight:600;
            color:#718096;cursor:pointer;border-bottom:2px solid transparent}}
  .exp-tab.active{{color:#2c5282;border-bottom-color:#2c5282}}
  .exp-body{{flex:1;overflow-y:auto;padding:16px 20px;display:flex;flex-direction:column;gap:10px}}
  .exp-btn{{display:flex;align-items:center;gap:10px;padding:11px 14px;border-radius:8px;
            border:1px solid #e2e8f0;background:white;cursor:pointer;font-size:.86rem;
            color:#1a2b4a;text-align:left;font-weight:500;transition:background .12s}}
  .exp-btn:hover{{background:#ebf4ff;border-color:#bee3f8}}
  .exp-btn .icon{{font-size:1.1rem;width:24px;text-align:center}}

  /* ── Build basket ── */
  /* Privacy options */
  .priv-lbl{{font-size:.7rem;font-weight:700;color:#718096;text-transform:uppercase;
             letter-spacing:.04em;margin-bottom:6px}}
  .priv-options{{display:flex;gap:8px;flex-wrap:wrap}}
  .priv-option{{display:flex;flex-direction:column;align-items:center;gap:3px}}
  .priv-btn{{padding:4px 12px;border-radius:12px;border:1px solid #e2e8f0;font-size:.78rem;
             font-weight:600;cursor:pointer;background:white;color:#718096}}
  .priv-btn.active{{background:#2c5282;color:white;border-color:#2c5282}}
  .priv-desc{{display:none;font-size:.66rem;color:#718096;text-align:center;line-height:1.3;margin-top:2px}}
  .anon-id{{width:100%;padding:5px 10px;border:1px solid #e2e8f0;border-radius:6px;
            font-size:.82rem;margin-top:4px;outline:none;display:none}}
  .anon-id:focus{{border-color:#bee3f8}}
  /* Basket summary */
  .basket-summary-row{{display:flex;align-items:center;justify-content:space-between;
                        padding:8px 12px;border-radius:8px;border:1px solid #e2e8f0;
                        margin-top:4px;font-size:.84rem}}
  .basket-sec-label{{font-weight:600;color:#2c5282}}
  .basket-sec-count{{color:#718096;font-size:.78rem}}
  .basket-empty{{padding:20px;text-align:center;color:#bbb;font-size:.84rem}}
  .exp-export-row{{display:flex;gap:8px;padding-top:8px;border-top:1px solid #f0f4f8;
                   margin-top:4px}}
  .exp-export-row button{{flex:1;padding:8px;border-radius:6px;border:1px solid #e2e8f0;
                          background:white;cursor:pointer;font-size:.78rem;font-weight:600;color:#2c5282}}
  .exp-export-row button:hover{{background:#ebf4ff}}

  /* ── Print styles ── */
  @media print{{
    .export-fab,.exp-overlay,.search-bar,.cond-toolbar,.obs-toolbar,.sec-toggle,.add-build-btn{{display:none!important}}
    .sec-body.collapsed{{display:block!important}}
    .obs-group-body.collapsed{{display:table!important}}
    body{{background:white}}
    .section,.banner{{box-shadow:none;border:1px solid #e2e8f0}}
  }}
</style>
</head>
<body>

<div class="header">
  <h1>🏥 FHIR Patient Clinical Summary</h1>
  <div class="meta">HAPI FHIR R4 · hapi.fhir.org · Generated: {gen_time} · Test data only</div>
</div>

<div class="banner-wrap">
  <div class="banner">
    <div class="banner-top">
      <div class="banner-name">
        <div class="lbl">Patient</div>
        <div class="big-name">{name}</div>
      </div>
      <div class="banner-pills">
        {warn_pill}
        <div class="id-pill">FHIR ID: {patient_id}</div>
      </div>
    </div>
    <div class="banner-stats">
      <div class="stat"><div class="stat-val">{dob}</div><div class="stat-lbl">Date of Birth</div></div>
      <div class="stat"><div class="stat-val">{gender}</div><div class="stat-lbl">Gender</div></div>
      <div class="stat"><div class="stat-val">{len(conditions)}</div><div class="stat-lbl">Conditions</div></div>
      <div class="stat"><div class="stat-val">{len(observations)}</div><div class="stat-lbl">Observations</div></div>
      <div class="stat"><div class="stat-val">{len(medications)}</div><div class="stat-lbl">Medications</div></div>
      <div class="stat"><div class="stat-val">{len(encounters)}</div><div class="stat-lbl">Encounters</div></div>
    </div>
  </div>
  <div class="abn-panel" id="abnPanel">
    <h3>⚠ Abnormal Values Detected</h3>
    <div id="abnItems"></div>
  </div>
</div>

<div class="container">

  <!-- CONDITIONS -->
  <div class="section">
    <div class="sec-header" onclick="toggleSection(this)">
      <h2>🩺 Conditions / Diagnoses &nbsp;<span style="font-weight:400;color:#aaa" id="condCount">({len(conditions)})</span></h2>
      <div class="sec-btns"><button class="add-build-btn" id="bbtn-conds" onclick="addToBasket('conds',event)">＋ Build</button><button class="remove-build-btn" id="rbtn-conds" onclick="removeFromBasket('conds',event)">✕ Remove</button></div>
      <span class="sec-toggle">▾</span>
    </div>
    <div class="sec-body" style="padding-bottom:14px">
      <div class="search-bar">
        <span class="search-icon">🔍</span>
        <select id="condColSel" onchange="renderConds()">
          <option value="-1">All columns</option>
          <option value="0">Condition</option>
          <option value="1">Onset</option>
          <option value="2">Status</option>
        </select>
        <input id="condSearch" type="text" placeholder="Search conditions…" oninput="renderConds()">
      </div>
      <div class="cond-toolbar">
        <button class="cond-tab active" id="ctab-active" onclick="setCondFilter('active',this)">Active</button>
        <button class="cond-tab" id="ctab-resolved" onclick="setCondFilter('resolved',this)">Resolved</button>
        <button class="cond-tab" id="ctab-all" onclick="setCondFilter('all',this)">All</button>
      </div>
      <table style="margin-top:8px">
        <thead><tr><th>Condition</th><th>Onset</th><th>Status</th></tr></thead>
        <tbody id="condTbody"></tbody>
      </table>
    </div>
  </div>

  <!-- OBSERVATIONS -->
  <div class="section">
    <div class="sec-header" onclick="toggleSection(this)">
      <h2>📊 Observations / Vitals &nbsp;<span style="font-weight:400;color:#aaa">({len(observations)})</span></h2>
      <div class="sec-btns"><button class="add-build-btn" id="bbtn-obs" onclick="addToBasket('obs',event)">＋ Build</button><button class="remove-build-btn" id="rbtn-obs" onclick="removeFromBasket('obs',event)">✕ Remove</button></div>
      <span class="sec-toggle">▾</span>
    </div>
    <div class="sec-body" style="padding:0">
      <div class="obs-toolbar">
        <button class="vtab active" id="vtab-grouped" onclick="setObsView('grouped',this)">By Date</button>
        <button class="vtab" id="vtab-flat" onclick="setObsView('flat',this)">All</button>
        <button class="expand-btn" id="expandBtn" onclick="toggleExpandAll()" title="Expand / collapse all date groups">Expand All</button>
        <div style="flex:1"></div>
        <select id="obsColSel" onchange="renderObs()">
          <option value="-1">All columns</option>
          <option value="0">Measurement</option>
          <option value="1">Value</option>
          <option value="2">Date</option>
        </select>
        <input id="obsSearch" type="text" placeholder="Search observations…" oninput="renderObs()">
      </div>
      <table>
        <thead><tr>
          <th style="padding-left:34px" id="obsMeasHdr">Measurement</th>
          <th>Value</th>
          <th>Date</th>
        </tr></thead>
      </table>
      <div id="obsContainer"></div>
    </div>
  </div>

  <!-- TRENDS -->
  <div class="section" id="chartsSection" style="display:none">
    <div class="sec-header" onclick="toggleSection(this)">
      <h2>📈 Observation Trends</h2>
      <div class="sec-btns"><button class="add-build-btn" id="bbtn-trends" onclick="addToBasket('trends',event)">＋ Build</button><button class="remove-build-btn" id="rbtn-trends" onclick="removeFromBasket('trends',event)">✕ Remove</button></div>
      <span class="sec-toggle">▾</span>
    </div>
    <div class="sec-body">
      <div class="charts-grid" id="chartsGrid"></div>
    </div>
  </div>

  <!-- MEDICATIONS -->
  <div class="section">
    <div class="sec-header" onclick="toggleSection(this)">
      <h2>💊 Medications &nbsp;<span style="font-weight:400;color:#aaa">({len(medications)})</span></h2>
      <div class="sec-btns"><button class="add-build-btn" id="bbtn-meds" onclick="addToBasket('meds',event)">＋ Build</button><button class="remove-build-btn" id="rbtn-meds" onclick="removeFromBasket('meds',event)">✕ Remove</button></div>
      <span class="sec-toggle">▾</span>
    </div>
    <div class="sec-body" style="padding:0 0 14px">
      <div class="search-bar">
        <span class="search-icon">🔍</span>
        <select id="medColSel" onchange="searchStatic('medTbody','medColSel','medSearch')">
          <option value="-1">All columns</option>
          <option value="0">Medication</option>
          <option value="1">Prescribed</option>
          <option value="2">Status</option>
        </select>
        <input id="medSearch" type="text" placeholder="Search medications…"
               oninput="searchStatic('medTbody','medColSel','medSearch')">
      </div>
      <table style="margin-top:4px">
        <thead><tr><th>Medication</th><th>Prescribed</th><th>Status</th></tr></thead>
        <tbody id="medTbody">{med_rows}</tbody>
      </table>
    </div>
  </div>

  <!-- ENCOUNTERS -->
  <div class="section">
    <div class="sec-header" onclick="toggleSection(this)">
      <h2>🏨 Encounter History &nbsp;<span style="font-weight:400;color:#aaa">({len(encounters)})</span></h2>
      <div class="sec-btns"><button class="add-build-btn" id="bbtn-encs" onclick="addToBasket('encs',event)">＋ Build</button><button class="remove-build-btn" id="rbtn-encs" onclick="removeFromBasket('encs',event)">✕ Remove</button></div>
      <span class="sec-toggle">▾</span>
    </div>
    <div class="sec-body" style="padding:0 0 14px">
      <div class="search-bar">
        <span class="search-icon">🔍</span>
        <select id="encColSel" onchange="searchStatic('encTbody','encColSel','encSearch')">
          <option value="-1">All columns</option>
          <option value="0">Date</option>
          <option value="1">Type</option>
          <option value="2">Class</option>
          <option value="3">Status</option>
        </select>
        <input id="encSearch" type="text" placeholder="Search encounters…"
               oninput="searchStatic('encTbody','encColSel','encSearch')">
      </div>
      <table style="margin-top:4px">
        <thead><tr><th>Date</th><th>Type</th><th>Class</th><th>Status</th></tr></thead>
        <tbody id="encTbody">{enc_rows}</tbody>
      </table>
    </div>
  </div>

</div>

<div class="footer">FHIR R4 · hapi.fhir.org · Built with Python + Chart.js · Goran Nikić</div>

<!-- Export FAB -->
<button class="export-fab" onclick="toggleExp()">⬇ Export</button>

<!-- Export Overlay -->
<div class="exp-overlay" id="expOverlay" onclick="closeExpOutside(event)">
  <div class="exp-panel" onclick="event.stopPropagation()">
    <div class="exp-head">
      <h3>⬇ Export Patient Data</h3>
      <button onclick="toggleExp()">✕</button>
    </div>
    <div class="exp-tabs">
      <button class="exp-tab active" id="etab-quick" onclick="switchExpTab('quick',this)">Quick Export</button>
      <button class="exp-tab" id="etab-build" onclick="switchExpTab('build',this)">Manual Build &nbsp;<span id="basketBadge" style="background:#2c5282;color:white;border-radius:10px;padding:1px 7px;font-size:.7rem"></span></button>
    </div>
    <!-- Quick Export -->
    <div class="exp-body" id="expTabQuick">
      <div style="font-size:.74rem;color:#999;margin-bottom:4px;text-transform:uppercase;letter-spacing:.04em">Export all data</div>
      <button class="exp-btn" onclick="quickPrint()"><span class="icon">🖨</span><div><div style="font-weight:600">Print / Save as PDF</div><div style="font-size:.74rem;color:#999">Opens browser print dialog</div></div></button>
      <button class="exp-btn" onclick="quickCSV()"><span class="icon">📊</span><div><div style="font-weight:600">Download CSV</div><div style="font-size:.74rem;color:#999">All sections as structured CSV</div></div></button>
      <button class="exp-btn" onclick="quickJSON()"><span class="icon">💾</span><div><div style="font-weight:600">Download JSON</div><div style="font-size:.74rem;color:#999">FHIR-like bundle format</div></div></button>
      <button class="exp-btn" onclick="quickText()"><span class="icon">📋</span><div><div style="font-weight:600">Copy Text Summary</div><div style="font-size:.74rem;color:#999">Clinical summary to clipboard</div></div></button>
    </div>
    <!-- Manual Build -->
    <div class="exp-body" id="expTabBuild" style="display:none">
      <div style="font-size:.74rem;color:#999;text-transform:uppercase;letter-spacing:.04em">Profile privacy</div>
      <div class="priv-options">
        <div class="priv-option">
          <button class="priv-btn active" id="priv-identified" onclick="setPrivacy('identified',this)">Identified</button>
          <span class="priv-desc">Full name · DOB · FHIR ID</span>
        </div>
        <div class="priv-option">
          <button class="priv-btn" id="priv-pseudonymous" onclick="setPrivacy('pseudonymous',this)">Pseudonymous</button>
          <span class="priv-desc">No birthday · FHIR ID only</span>
        </div>
        <div class="priv-option">
          <button class="priv-btn" id="priv-anonymous" onclick="setPrivacy('anonymous',this)">Anonymous</button>
          <span class="priv-desc">No birthday · your own ID</span>
        </div>
      </div>
      <input class="anon-id" id="anonIdInput" placeholder="Enter anonymous ID (e.g. PAT-001)…">
      <div style="font-size:.74rem;color:#999;text-transform:uppercase;letter-spacing:.04em;margin-top:4px">Use ＋ Build buttons in each section to add data</div>
      <div id="basketContent"><div class="basket-empty">No items added yet</div></div>
      <div class="exp-export-row">
        <button onclick="exportBasket('csv')">📊 CSV</button>
        <button onclick="exportBasket('json')">💾 JSON</button>
        <button onclick="exportBasket('text')">📋 Copy text</button>
        <button onclick="exportBasket('pdf')">🖨 PDF</button>
      </div>
    </div>
  </div>
</div>

<script>
// ── Data ──────────────────────────────────────────────────────────────────
var ABNORMAL  = {abnormal_js};
var COND_DATA = {cond_js};
var OBS_DATA  = {obs_js};

// ── Helpers ───────────────────────────────────────────────────────────────
function statusBadge(s) {{
  var color='#718096', bg='#edf2f7', sl=s.toLowerCase();
  if (['active','recurrence','relapse'].indexOf(sl)>-1) {{ color='#276749'; bg='#f0fff4'; }}
  else if (['resolved','inactive','remission'].indexOf(sl)>-1) {{ color='#2b6cb0'; bg='#ebf8ff'; }}
  return '<span style="background:'+bg+';color:'+color+';padding:2px 10px;border-radius:12px;font-size:.74rem;font-weight:700">'+s+'</span>';
}}
function mkBadge(flag) {{
  if (flag==='high') return '&nbsp;<span style="background:#fff5f5;color:#c53030;padding:1px 7px;border-radius:10px;font-size:.72rem;font-weight:700">▲ HIGH</span>';
  if (flag==='low')  return '&nbsp;<span style="background:#ebf8ff;color:#2b6cb0;padding:1px 7px;border-radius:10px;font-size:.72rem;font-weight:700">▼ LOW</span>';
  return '';
}}

// ── Abnormal panel ────────────────────────────────────────────────────────
function toggleAbnPanel() {{
  var panel=document.getElementById('abnPanel'), pill=document.getElementById('warnPill');
  var open=panel.classList.toggle('open');
  pill.innerHTML=pill.innerHTML.replace(open?'▾':'▴', open?'▴':'▾');
  if (open && !document.getElementById('abnItems').children.length) {{
    var c=document.getElementById('abnItems');
    ABNORMAL.forEach(function(a) {{
      var fc=a.flag==='high'?'#c53030':'#2b6cb0', ft=a.flag==='high'?'▲ HIGH':'▼ LOW';
      var d=document.createElement('div'); d.className='abn-item';
      d.innerHTML='<span class="abn-name">'+a.name+'</span>'+
        '<span style="color:'+fc+';font-weight:700">'+a.value+' &nbsp;'+ft+'</span>'+
        '<span class="abn-range">Normal: '+a.range+'</span>'+
        '<span class="abn-date">'+a.date+'</span>';
      c.appendChild(d);
    }});
  }}
}}

// ── Collapsible sections ──────────────────────────────────────────────────
function toggleSection(hdr) {{
  var body=hdr.nextElementSibling, tog=hdr.querySelector('.sec-toggle');
  body.classList.toggle('collapsed'); tog.classList.toggle('collapsed');
}}

// ── CONDITIONS ────────────────────────────────────────────────────────────
var condFilter='active';
function setCondFilter(f,btn) {{
  condFilter=f;
  document.querySelectorAll('.cond-tab').forEach(function(t){{t.classList.remove('active');}});
  btn.classList.add('active');
  renderConds();
}}
function renderConds() {{
  var q=(document.getElementById('condSearch').value||'').toLowerCase();
  var col=parseInt(document.getElementById('condColSel').value);
  // compute counts for tab labels
  var activeCnt=0, resolvedCnt=0;
  COND_DATA.forEach(function(c){{
    var sl=c.status.toLowerCase();
    if (['active','recurrence','relapse'].indexOf(sl)>-1) activeCnt++;
    else if (['resolved','inactive','remission'].indexOf(sl)>-1) resolvedCnt++;
  }});
  document.getElementById('ctab-active').textContent='Active ('+activeCnt+')';
  document.getElementById('ctab-resolved').textContent='Resolved ('+resolvedCnt+')';
  document.getElementById('ctab-all').textContent='All ('+COND_DATA.length+')';

  var pool=COND_DATA.filter(function(c){{
    var sl=c.status.toLowerCase();
    if (condFilter==='active') return ['active','recurrence','relapse'].indexOf(sl)>-1;
    if (condFilter==='resolved') return ['resolved','inactive','remission'].indexOf(sl)>-1;
    return true;
  }});
  if (q) pool=pool.filter(function(c){{
    var fields=[c.display, c.onset, c.status];
    return col===-1 ? fields.some(function(f){{return f.toLowerCase().includes(q);}})
                    : (fields[col]||'').toLowerCase().includes(q);
  }});
  condCurrentPool = pool;
  var tbody=document.getElementById('condTbody');
  tbody.innerHTML='';
  if (!pool.length) {{ tbody.innerHTML='<tr><td colspan="3" class="empty">No matching conditions</td></tr>'; return; }}
  pool.forEach(function(c){{
    var tr=document.createElement('tr');
    tr.innerHTML='<td>'+c.display+'</td><td>'+c.onset+'</td><td>'+statusBadge(c.status)+'</td>';
    tbody.appendChild(tr);
  }});
}}

// ── OBSERVATIONS ──────────────────────────────────────────────────────────
var obsView='grouped', allExpanded=false;
function setObsView(v,btn) {{
  obsView=v;
  document.querySelectorAll('.vtab').forEach(function(t){{t.classList.remove('active');}});
  btn.classList.add('active');
  document.getElementById('expandBtn').style.display=(v==='grouped')?'':'none';
  document.getElementById('obsMeasHdr').style.paddingLeft=(v==='grouped')?'34px':'10px';
  renderObs();
}}
function toggleExpandAll() {{
  allExpanded=!allExpanded;
  document.getElementById('expandBtn').textContent=allExpanded?'Collapse All':'Expand All';
  document.querySelectorAll('.obs-group-body').forEach(function(b){{
    b.classList.toggle('collapsed',!allExpanded);
  }});
  document.querySelectorAll('.obs-group-chev').forEach(function(ch){{
    ch.classList.toggle('collapsed',!allExpanded);
  }});
}}
function renderObs() {{
  var q=(document.getElementById('obsSearch').value||'').toLowerCase();
  var col=parseInt(document.getElementById('obsColSel').value);
  var pool=OBS_DATA;
  if (q) pool=pool.filter(function(o){{
    var fields=[o.name, o.value, o.date];
    return col===-1 ? fields.some(function(f){{return (f||'').toLowerCase().includes(q);}})
                    : (fields[col]||'').toLowerCase().includes(q);
  }});
  obsCurrentPool = pool;
  var container=document.getElementById('obsContainer');
  container.innerHTML='';
  if (!pool.length) {{ container.innerHTML='<p class="empty" style="padding:20px 10px">No matching observations</p>'; return; }}

  if (obsView==='flat') {{
    var tbl=document.createElement('table');
    tbl.style.cssText='width:100%;border-collapse:collapse';
    pool.forEach(function(o){{
      var tr=document.createElement('tr');
      var bg=o.flag==='high'?'#fff8f8':o.flag==='low'?'#f0f7ff':'';
      if (bg) tr.style.background=bg;
      tr.innerHTML='<td style="padding:9px 10px;font-size:.87rem;border-bottom:1px solid #f0f4f8">'+o.name+'</td>'+
        '<td style="padding:9px 10px;font-size:.87rem;border-bottom:1px solid #f0f4f8"><strong>'+o.value+'</strong>'+mkBadge(o.flag)+'</td>'+
        '<td style="padding:9px 10px;font-size:.87rem;border-bottom:1px solid #f0f4f8;color:#999">'+o.date+'</td>';
      tbl.appendChild(tr);
    }});
    container.appendChild(tbl);
    return;
  }}
  // grouped view
  var groups={{}}, order=[];
  pool.forEach(function(o){{
    var d=o.date||'Unknown date';
    if (!groups[d]) {{ groups[d]=[]; order.push(d); }}
    groups[d].push(o);
  }});
  order.forEach(function(date, gi){{
    var rows=groups[date];
    var wrap=document.createElement('div'); wrap.className='obs-group';
    var hdr=document.createElement('div'); hdr.className='obs-group-hdr';
    var initCollapsed=(gi>0 && !allExpanded);
    hdr.innerHTML='📅 '+date+
      '<span class="obs-group-cnt">'+rows.length+' measurement'+(rows.length>1?'s':'')+'</span>'+
      '<span class="obs-group-chev'+(initCollapsed?' collapsed':'')+'">▾</span>';
    var body=document.createElement('table');
    body.className='obs-group-body'+(initCollapsed?' collapsed':'');
    body.style.cssText='width:100%;border-collapse:collapse';
    rows.forEach(function(o){{
      var tr=document.createElement('tr');
      var bg=o.flag==='high'?'#fff8f8':o.flag==='low'?'#f0f7ff':'';
      if (bg) tr.style.background=bg;
      tr.dataset.name=o.name; tr.dataset.value=o.value; tr.dataset.flag=o.flag||''; tr.dataset.date=o.date;
      tr.innerHTML='<td style="padding:9px 10px 9px 34px;font-size:.87rem;border-bottom:1px solid #f0f4f8">'+o.name+'</td>'+
        '<td style="padding:9px 10px;font-size:.87rem;border-bottom:1px solid #f0f4f8"><strong>'+o.value+'</strong>'+mkBadge(o.flag)+'</td>'+
        '<td style="padding:9px 10px;font-size:.87rem;border-bottom:1px solid #f0f4f8;color:#999">'+o.date+'</td>';
      body.appendChild(tr);
    }});
    hdr.onclick=function(){{
      body.classList.toggle('collapsed');
      hdr.querySelector('.obs-group-chev').classList.toggle('collapsed');
    }};
    wrap.appendChild(hdr); wrap.appendChild(body); container.appendChild(wrap);
  }});
}}

// ── STATIC TABLE SEARCH (Medications, Encounters) ─────────────────────────
function searchStatic(tbodyId, colSelId, inputId) {{
  var q=(document.getElementById(inputId).value||'').toLowerCase();
  var col=parseInt(document.getElementById(colSelId).value);
  document.querySelectorAll('#'+tbodyId+' tr[data-row]').forEach(function(tr){{
    if (!q) {{ tr.style.display=''; return; }}
    var tds=tr.querySelectorAll('td[data-col]');
    var match=false;
    tds.forEach(function(td,i){{ if (col===-1||col===i) if (td.textContent.toLowerCase().includes(q)) match=true; }});
    tr.style.display=match?'':'none';
  }});
}}

// ── CURRENT POOLS & PATIENT IDENTITY ─────────────────────────────────────
var condCurrentPool = [];
var obsCurrentPool  = [];
var PT = {{name:"{name}", dob:"{dob}", gender:"{gender}", fhir_id:"{patient_id}"}};

// ── INIT ──────────────────────────────────────────────────────────────────
renderConds();
renderObs();

// ── BASKET STATE ──────────────────────────────────────────────────────────
var BASKET = {{conds:[], obs:[], trends:[], meds:[], encs:[]}};
var PRIVACY = 'identified';

// ── EXPORT FAB / MODAL ────────────────────────────────────────────────────
function toggleExp() {{
  document.getElementById('expOverlay').classList.toggle('open');
}}
function closeExpOutside(e) {{
  if (e.target === document.getElementById('expOverlay')) toggleExp();
}}
function switchExpTab(tab, btn) {{
  document.querySelectorAll('.exp-tab').forEach(function(t){{t.classList.remove('active');}});
  btn.classList.add('active');
  document.getElementById('expTabQuick').style.display = tab==='quick' ? '' : 'none';
  document.getElementById('expTabBuild').style.display = tab==='build' ? '' : 'none';
  if (tab==='build') renderBasket();
}}

// ── PRIVACY ───────────────────────────────────────────────────────────────
function setPrivacy(mode, btn) {{
  PRIVACY = mode;
  // Update active button and show only this option's description
  document.querySelectorAll('.priv-option').forEach(function(opt){{
    var b = opt.querySelector('.priv-btn');
    var d = opt.querySelector('.priv-desc');
    var isActive = (b === btn);
    b.classList.toggle('active', isActive);
    if (d) d.style.display = isActive ? 'block' : 'none';
  }});
  document.getElementById('anonIdInput').style.display = mode==='anonymous' ? 'block' : 'none';
}}
function getProfileForExport() {{
  if (PRIVACY==='identified')   return {{type:'identified',   name:PT.name, dob:PT.dob, gender:PT.gender, fhir_id:PT.fhir_id}};
  if (PRIVACY==='pseudonymous') return {{type:'pseudonymous', fhir_id:PT.fhir_id, gender:PT.gender}};
  var aid = document.getElementById('anonIdInput').value || 'ANON';
  return {{type:'anonymous', anon_id:aid, gender:PT.gender}};
}}

// ── ADD TO BASKET ─────────────────────────────────────────────────────────
function addToBasket(section, e) {{
  e.stopPropagation();
  // Check the section is expanded — user must see what they're adding
  var hdr = document.getElementById('bbtn-'+section);
  var secBody = hdr ? hdr.closest('.section').querySelector('.sec-body') : null;
  if (secBody && secBody.classList.contains('collapsed')) {{
    if (hdr) {{
      hdr.classList.add('warn');
      hdr.textContent = '⚠ Expand first';
      setTimeout(function(){{ hdr.classList.remove('warn'); hdr.textContent='＋ Build'; }}, 2000);
    }}
    return;
  }}
  var items = [];
  if (section === 'conds') {{
    items = condCurrentPool.map(function(c){{return {{display:c.display, onset:c.onset, status:c.status}};}});
  }} else if (section === 'obs') {{
    if (obsView === 'flat') {{
      items = obsCurrentPool.map(function(o){{return {{name:o.name, value:o.value, flag:o.flag||'', date:o.date}};}});
    }} else {{
      // only expanded groups
      document.querySelectorAll('.obs-group').forEach(function(g){{
        var body = g.querySelector('.obs-group-body');
        if (!body || body.classList.contains('collapsed')) return;
        body.querySelectorAll('tr').forEach(function(tr){{
          if (tr.dataset.name) items.push({{name:tr.dataset.name, value:tr.dataset.value, flag:tr.dataset.flag||'', date:tr.dataset.date}});
        }});
      }});
    }}
  }} else if (section === 'trends') {{
    Object.entries(CHART_DATA).forEach(function(e){{ items.push({{series:e[0], data:e[1]}}); }});
  }} else if (section === 'meds') {{
    document.querySelectorAll('#medTbody tr[data-row]').forEach(function(tr){{
      if (tr.style.display === 'none') return;
      var tds = tr.querySelectorAll('td[data-col]');
      if (tds.length>=3) items.push({{display:tds[0].textContent, authored:tds[1].textContent, status:tds[2].textContent}});
    }});
  }} else if (section === 'encs') {{
    document.querySelectorAll('#encTbody tr[data-row]').forEach(function(tr){{
      if (tr.style.display === 'none') return;
      var tds = tr.querySelectorAll('td[data-col]');
      if (tds.length>=4) items.push({{date:tds[0].textContent, type:tds[1].textContent, cls:tds[2].textContent, status:tds[3].textContent}});
    }});
  }}
  BASKET[section] = items;
  updateBasketBadge();
  renderBasket();
  var btn = document.getElementById('bbtn-'+section);
  if (btn) {{
    btn.classList.add('added');
    btn.textContent = '✓ ' + items.length + ' added';
    setTimeout(function(){{ btn.classList.remove('added'); btn.textContent='＋ Build'; }}, 2000);
  }}
  // Show Remove button
  var rbtn = document.getElementById('rbtn-'+section);
  if (rbtn) rbtn.style.display = 'inline-block';
}}

function updateBasketBadge() {{
  var total = Object.values(BASKET).reduce(function(s,a){{return s+a.length;}},0);
  var badge = document.getElementById('basketBadge');
  badge.textContent = total > 0 ? total : '';
  badge.style.display = total > 0 ? '' : 'none';
}}

// ── RENDER BASKET ─────────────────────────────────────────────────────────
function renderBasket() {{
  var html = '';
  var secs = [
    ['conds','🩺 Conditions'],
    ['obs',  '📊 Observations'],
    ['trends','📈 Trends'],
    ['meds', '💊 Medications'],
    ['encs', '🏨 Encounters']
  ];
  secs.forEach(function(s){{
    var key=s[0], label=s[1];
    var arr=BASKET[key];
    if (!arr.length) return;
    html += '<div class="basket-summary-row"><span class="basket-sec-label">'+label+'</span>'+
      '<span class="basket-sec-count">('+arr.length+')</span></div>';
  }});
  var el = document.getElementById('basketContent');
  el.innerHTML = html || '<div class="basket-empty">No items added yet. Use ＋ Build buttons in each section.</div>';
}}

function removeFromBasket(section, e) {{
  e.stopPropagation();
  BASKET[section] = [];
  updateBasketBadge();
  renderBasket();
  var rbtn = document.getElementById('rbtn-'+section);
  if (rbtn) rbtn.style.display = 'none';
}}

// Event delegation for dynamically-built basket buttons
document.addEventListener('click', function(e) {{
  if (e.target.classList.contains('basket-clear-btn')) {{
    clearBasketSection(e.target.dataset.key);
  }}
  if (e.target.classList.contains('basket-remove')) {{
    removeBasketItem(e.target.dataset.key, parseInt(e.target.dataset.idx));
  }}
}});

// ── QUICK EXPORTS ─────────────────────────────────────────────────────────
function quickPrint() {{ window.print(); }}

function dlFile(content, filename, mime) {{
  var a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([content], {{type:mime}}));
  a.download = filename; a.click();
}}

function quickCSV() {{
  var lines = ['FHIR Patient Export – ' + PT.name + ' – ' + new Date().toLocaleDateString(),''];
  lines.push('## PROFILE'); lines.push('Name,DOB,Gender,FHIR ID');
  lines.push([PT.name,PT.dob,PT.gender,PT.fhir_id].join(','));
  lines.push('','## CONDITIONS','Condition,Onset,Status');
  COND_DATA.forEach(function(c){{lines.push(['"'+c.display+'"',c.onset,c.status].join(','));}});
  lines.push('','## OBSERVATIONS','Measurement,Value,Flag,Date');
  OBS_DATA.forEach(function(o){{lines.push(['"'+o.name+'"','"'+o.value+'"',o.flag,o.date].join(','));}});
  lines.push('','## MEDICATIONS','Medication,Prescribed,Status');
  document.querySelectorAll('#medTbody tr[data-row]').forEach(function(tr){{
    var t=tr.querySelectorAll('td[data-col]');
    if(t.length>=3) lines.push(['"'+t[0].textContent+'"',t[1].textContent,t[2].textContent].join(','));
  }});
  lines.push('','## ENCOUNTERS','Date,Type,Class,Status');
  document.querySelectorAll('#encTbody tr[data-row]').forEach(function(tr){{
    var t=tr.querySelectorAll('td[data-col]');
    if(t.length>=4) lines.push([t[0].textContent,'"'+t[1].textContent+'"',t[2].textContent,t[3].textContent].join(','));
  }});
  dlFile(lines.join('\\n'), 'patient_export_'+PT.fhir_id+'.csv', 'text/csv');
}}

function quickJSON() {{
  var bundle = {{resourceType:'Bundle',type:'collection',timestamp:new Date().toISOString(),
    patient:PT, conditions:COND_DATA, observations:OBS_DATA}};
  dlFile(JSON.stringify(bundle,null,2),'patient_export_'+PT.fhir_id+'.json','application/json');
}}

function quickText() {{
  var NL='\\n';
  var t = 'PATIENT CLINICAL SUMMARY'+NL+'='.repeat(40)+NL;
  t += 'Name: '+PT.name+NL+'DOB: '+PT.dob+NL+'Gender: '+PT.gender+NL+'FHIR ID: '+PT.fhir_id+NL+NL;
  t += 'CONDITIONS ('+COND_DATA.length+')'+NL+'-'.repeat(30)+NL;
  COND_DATA.forEach(function(c){{t += '- '+c.display+' | '+c.onset+' | '+c.status+NL;}});
  t += NL+'OBSERVATIONS ('+OBS_DATA.length+')'+NL+'-'.repeat(30)+NL;
  OBS_DATA.forEach(function(o){{t += '- '+o.name+': '+o.value+(o.flag?' ['+o.flag.toUpperCase()+']':'')+' ('+o.date+')'+NL;}});
  navigator.clipboard.writeText(t).then(function(){{alert('Text summary copied to clipboard!');}}).catch(function(){{prompt('Copy this summary:',t);}});
}}

// ── BASKET EXPORT ─────────────────────────────────────────────────────────
function exportBasket(fmt) {{
  var prof = getProfileForExport();
  if (fmt==='json') {{
    var out = {{export_type:'manual_build', privacy:PRIVACY, profile:prof,
      conditions:BASKET.conds, observations:BASKET.obs, trends:BASKET.trends,
      medications:BASKET.meds, encounters:BASKET.encs}};
    dlFile(JSON.stringify(out,null,2),'build_export_'+new Date().getTime()+'.json','application/json');
  }} else if (fmt==='csv') {{
    var lines=['Manual Build Export','Privacy: '+PRIVACY,''];
    var ph = prof.name||prof.fhir_id||prof.anon_id||'';
    lines.push('## PROFILE'); Object.entries(prof).forEach(function(e){{lines.push(e[0]+','+e[1]);}});
    if (BASKET.conds.length) {{ lines.push('','## CONDITIONS','Condition,Onset,Status'); BASKET.conds.forEach(function(c){{lines.push(['"'+c.display+'"',c.onset,c.status].join(','));}}); }}
    if (BASKET.obs.length)   {{ lines.push('','## OBSERVATIONS','Measurement,Value,Flag,Date'); BASKET.obs.forEach(function(o){{lines.push(['"'+o.name+'"','"'+o.value+'"',o.flag,o.date].join(','));}}); }}
    if (BASKET.meds.length)  {{ lines.push('','## MEDICATIONS','Medication,Prescribed,Status'); BASKET.meds.forEach(function(m){{lines.push(['"'+m.display+'"',m.authored,m.status].join(','));}}); }}
    if (BASKET.encs.length)  {{ lines.push('','## ENCOUNTERS','Date,Type,Class,Status'); BASKET.encs.forEach(function(e){{lines.push([e.date,'"'+e.type+'"',e.cls,e.status].join(','));}}); }}
    dlFile(lines.join('\\n'),'build_export_'+new Date().getTime()+'.csv','text/csv');
  }} else if (fmt==='text') {{
    var NL='\\n';
    var t = 'MANUAL BUILD EXPORT'+NL+'Privacy: '+PRIVACY.toUpperCase()+NL+'='.repeat(36)+NL;
    Object.entries(prof).forEach(function(kv){{t+=kv[0]+': '+kv[1]+NL;}});
    if(BASKET.conds.length){{t+=NL+'CONDITIONS'+NL; BASKET.conds.forEach(function(c){{t+='- '+c.display+' ('+c.status+')'+NL;}});}}
    if(BASKET.obs.length)  {{t+=NL+'OBSERVATIONS'+NL; BASKET.obs.forEach(function(o){{t+='- '+o.name+': '+o.value+(o.flag?' ['+o.flag.toUpperCase()+']':'')+NL;}});}}
    if(BASKET.meds.length) {{t+=NL+'MEDICATIONS'+NL; BASKET.meds.forEach(function(m){{t+='- '+m.display+NL;}});}}
    if(BASKET.encs.length) {{t+=NL+'ENCOUNTERS'+NL; BASKET.encs.forEach(function(enc){{t+='- '+enc.date+' - '+enc.type+NL;}});}}
    navigator.clipboard.writeText(t).then(function(){{alert('Build copied to clipboard!');}}).catch(function(){{prompt('Copy:',t);}});
  }} else if (fmt==='pdf') {{
    var prof = getProfileForExport();
    var NL = '<br>';
    var rows = '';
    var profLabels = {{type:'Privacy type',name:'Name',dob:'Date of birth',gender:'Gender',fhir_id:'FHIR ID',anon_id:'Anonymous ID'}};
    Object.entries(prof).forEach(function(kv){{
      var lbl = profLabels[kv[0]] || kv[0];
      rows+='<tr><td><b>'+lbl+'</b></td><td>'+kv[1]+'</td></tr>';
    }});
    var secs = '';
    var TH = 'style="background:#edf2f7;padding:7px 14px;text-align:left;font-size:.8rem;font-weight:700;color:#4a5568;border-bottom:2px solid #cbd5e0"';
    var TD = 'style="padding:7px 14px;border-bottom:1px solid #e2e8f0;font-size:.85rem;vertical-align:top"';
    var TD_FLAG_H = 'style="padding:7px 14px;border-bottom:1px solid #e2e8f0;font-size:.85rem;color:#c53030;font-weight:700"';
    var TD_FLAG_L = 'style="padding:7px 14px;border-bottom:1px solid #e2e8f0;font-size:.85rem;color:#2b6cb0;font-weight:700"';
    function tbl(headers, rows2){{
      var h='<table style="width:100%;border-collapse:collapse;margin-bottom:4px"><thead><tr>';
      headers.forEach(function(hd){{h+='<th '+TH+'>'+hd+'</th>';}});
      h+='</tr></thead><tbody>'+rows2+'</tbody></table>';
      return h;
    }}
    function secHead(label, count){{
      return '<h3 style="margin:22px 0 8px;color:#2c5282;font-size:1rem;border-bottom:2px solid #2c5282;padding-bottom:4px">'+label+' <span style="color:#718096;font-weight:400">('+count+')</span></h3>';
    }}
    if (BASKET.conds.length) {{
      var r=''; BASKET.conds.forEach(function(c){{r+='<tr><td '+TD+'>'+c.display+'</td><td '+TD+'>'+c.onset+'</td><td '+TD+'>'+c.status+'</td></tr>';}});
      secs+=secHead('Conditions',BASKET.conds.length)+tbl(['Condition','Onset','Status'],r);
    }}
    if (BASKET.obs.length) {{
      var r=''; BASKET.obs.forEach(function(o){{
        var ftd=(o.flag==='high')?TD_FLAG_H:(o.flag==='low')?TD_FLAG_L:TD;
        var fv=(o.flag==='high')?'▲ HIGH':(o.flag==='low')?'▼ LOW':'';
        r+='<tr><td '+TD+'>'+o.name+'</td><td '+TD+'>'+o.value+'</td><td '+ftd+'>'+fv+'</td><td '+TD+'>'+o.date+'</td></tr>';
      }});
      secs+=secHead('Observations',BASKET.obs.length)+tbl(['Measurement','Value','Flag','Date'],r);
    }}
    if (BASKET.trends.length) {{
      BASKET.trends.forEach(function(t){{
        var r=''; t.data.forEach(function(pt){{r+='<tr><td '+TD+'>'+pt[0]+'</td><td '+TD+'>'+pt[1]+'</td></tr>';}});
        secs+=secHead(t.series,t.data.length+' points')+tbl(['Date','Value'],r);
      }});
    }}
    if (BASKET.meds.length) {{
      var r=''; BASKET.meds.forEach(function(m){{r+='<tr><td '+TD+'>'+m.display+'</td><td '+TD+'>'+m.authored+'</td><td '+TD+'>'+m.status+'</td></tr>';}});
      secs+=secHead('Medications',BASKET.meds.length)+tbl(['Medication','Prescribed','Status'],r);
    }}
    if (BASKET.encs.length) {{
      var r=''; BASKET.encs.forEach(function(enc){{r+='<tr><td '+TD+'>'+enc.date+'</td><td '+TD+'>'+enc.type+'</td><td '+TD+'>'+enc.cls+'</td><td '+TD+'>'+enc.status+'</td></tr>';}});
      secs+=secHead('Encounters',BASKET.encs.length)+tbl(['Date','Type','Class','Status'],r);
    }}
    var win = window.open('','_blank','width=860,height=960');
    if (!win) {{ alert('Please allow pop-ups for this page to use PDF export.'); return; }}
    win.document.write('<!DOCTYPE html><html><head><title>Clinical Summary Export</title>'+
      '<style>body{{font-family:Arial,sans-serif;margin:40px;color:#2d3748;font-size:14px;max-width:900px}}'+
      'h1{{color:#2c5282;margin-bottom:4px;font-size:1.6rem}}'+
      '.subtitle{{color:#4a5568;font-size:.9rem;margin:0 0 20px}}'+
      '.profile-tbl{{border-collapse:collapse;margin-bottom:24px}}'+
      '.profile-tbl td{{padding:5px 24px 5px 0;vertical-align:top;font-size:.9rem}}'+
      '.profile-tbl td:first-child{{font-weight:700;color:#2c5282;white-space:nowrap}}'+
      '@media print{{.no-print{{display:none}}}}</style>'+
      '</head><body>'+
      '<h1>Patient Clinical Summary</h1>'+
      '<p class="subtitle">Privacy mode: <b>'+PRIVACY.charAt(0).toUpperCase()+PRIVACY.slice(1)+'</b> &nbsp;·&nbsp; Generated: '+new Date().toLocaleDateString()+'</p>'+
      '<table class="profile-tbl">'+rows+'</table>'+secs+
      '<div class="no-print" style="margin-top:32px;text-align:right">'+
      '<button onclick="window.print()" style="padding:9px 22px;background:#2c5282;color:white;border:none;border-radius:6px;cursor:pointer;font-size:14px;font-weight:600">🖨 Print / Save as PDF</button></div>'+
      '</body></html>');
    win.document.close();
  }}
}}

// ── Charts ───────────────────────────────────────────────────────────────
var CHART_DATA = {chart_js_str};
var COLORS = {json.dumps(CHART_COLORS)};

var entries = Object.entries(CHART_DATA);
if (entries.length > 0) {{
  document.getElementById('chartsSection').style.display = 'block';
  var grid = document.getElementById('chartsGrid');
  entries.forEach(function(entry, i) {{
    var seriesName = entry[0], points = entry[1];
    var box = document.createElement('div');
    box.className = 'chart-box';
    box.innerHTML = '<h4>' + seriesName + '</h4><canvas id="chart' + i + '"></canvas>';
    grid.appendChild(box);
    var labels = points.map(function(p) {{ return p[0]; }});
    var values = points.map(function(p) {{ return p[1]; }});
    new Chart(document.getElementById('chart' + i), {{
      type: 'line',
      data: {{
        labels: labels,
        datasets: [{{
          label: seriesName,
          data: values,
          borderColor: COLORS[i % COLORS.length],
          backgroundColor: COLORS[i % COLORS.length] + '22',
          borderWidth: 2,
          pointRadius: 4,
          tension: 0.3,
          fill: true
        }}]
      }},
      options: {{
        responsive: true,
        plugins: {{ legend: {{ display: false }} }},
        scales: {{
          x: {{ ticks: {{ font: {{ size: 10 }} }} }},
          y: {{ ticks: {{ font: {{ size: 10 }} }} }}
        }}
      }}
    }});
  }});
}}
</script>
</body>
</html>"""


# ── CSV export ───────────────────────────────────────────────────────────

def export_csv(patient, conditions, observations, medications, encounters, out_dir):
    """Export all patient data to CSV files inside out_dir."""
    os.makedirs(out_dir, exist_ok=True)

    # 1. Demographics
    with open(os.path.join(out_dir, "patient.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["field", "value"])
        w.writerow(["id",          patient.get("id","")])
        w.writerow(["name",        parse_name(patient)])
        w.writerow(["birth_date",  patient.get("birthDate","")])
        w.writerow(["gender",      patient.get("gender","")])

    # 2. Conditions
    with open(os.path.join(out_dir, "conditions.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["condition", "onset_date", "clinical_status"])
        for c in [parse_condition(x) for x in conditions]:
            w.writerow([c["display"], c["onset"], c["status"]])

    # 3. Observations
    with open(os.path.join(out_dir, "observations.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["observation", "value", "unit", "date", "loinc", "abnormal_flag"])
        for obs in observations:
            loinc   = get_loinc(obs)
            code    = obs.get("code", {})
            display = (code.get("text") or
                       code.get("coding", [{}])[0].get("display", "Unknown"))
            date_str = (obs.get("effectiveDateTime") or obs.get("issued",""))[:10]
            num, val_str, unit = parse_obs_value(obs)

            flag = ""
            if isinstance(num, (int, float)):
                flag = check_abnormal(loinc, num)
            elif isinstance(num, list):
                for cl, cv in num:
                    f2 = check_abnormal(cl, cv)
                    if f2: flag = f2; break

            w.writerow([display, val_str, unit, date_str, loinc, flag])

    # 4. Medications
    with open(os.path.join(out_dir, "medications.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["medication", "authored_date", "status"])
        for m in [parse_medication(x) for x in medications]:
            w.writerow([m["display"], m["authored"], m["status"]])

    # 5. Encounters
    with open(os.path.join(out_dir, "encounters.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "type", "class", "status"])
        for e in [parse_encounter(x) for x in encounters]:
            w.writerow([e["date"], e["type"], e["class"], e["status"]])

    print(f"\n  CSV files written to: {out_dir}/")
    for fname in ["patient.csv","conditions.csv","observations.csv",
                  "medications.csv","encounters.csv"]:
        path = os.path.join(out_dir, fname)
        rows = sum(1 for _ in open(path, encoding="utf-8")) - 1  # subtract header
        print(f"    {fname:<22} {rows} rows")


# ── Main ──────────────────────────────────────────────────────────────────

def main():
    print("=" * 48)
    print("   FHIR Patient Clinical Summary")
    print("=" * 48)

    args       = sys.argv[1:]
    export_csv_flag = "--csv" in args
    args       = [a for a in args if a != "--csv"]

    if args:
        patient_id = args[0]
        print(f"\nUsing patient ID: {patient_id}")
    else:
        print("\n  1 - Search by patient name")
        print("  2 - Enter patient ID directly")
        choice = input("\nChoice [1/2]: ").strip()

        if choice == "1":
            query = input("Enter name to search: ").strip()
            if not query: return
            print(f"\nSearching for '{query}'...")
            try:
                results = search_patients(query)
            except Exception as e:
                print(f"Search failed: {e}"); return
            if not results:
                print("No patients found."); return
            print(f"\nFound {len(results)} patient(s):")
            for i, (pid, pname) in enumerate(results):
                print(f"  [{i}] {pname:<42} ID: {pid}")
            idx = input("\nEnter number to select: ").strip()
            try:
                patient_id = results[int(idx)][0]
            except (ValueError, IndexError):
                print("Invalid selection."); return
        else:
            patient_id = input("Enter patient ID: ").strip()

    print(f"\nFetching data for patient {patient_id} ...")
    print("-" * 48)

    try:
        patient      = get_patient(patient_id);      print(f"  ✓ Patient:      {parse_name(patient)}")
        conditions   = get_conditions(patient_id);   print(f"  ✓ Conditions:   {len(conditions)}")
        observations = get_observations(patient_id); print(f"  ✓ Observations: {len(observations)}")
        medications  = get_medications(patient_id);  print(f"  ✓ Medications:  {len(medications)}")
        encounters   = get_encounters(patient_id);   print(f"  ✓ Encounters:   {len(encounters)}")
    except requests.exceptions.HTTPError as e:
        print(f"\n✗ HTTP error: {e}"); return
    except requests.exceptions.ConnectionError:
        print("\n✗ Cannot connect to hapi.fhir.org"); return
    except Exception as e:
        print(f"\n✗ Error: {e}"); return

    chart_data = build_chart_data(observations)
    print(f"\n  → {len(chart_data)} observation series available for charting")

    print("\nGenerating HTML report...")
    html = generate_html(patient, conditions, observations, medications, encounters)

    out = f"patient_summary_{patient_id}.html"
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"\n✅ HTML saved: {out}")

    if export_csv_flag:
        out_dir = f"patient_{patient_id}_csv"
        export_csv(patient, conditions, observations, medications, encounters, out_dir)

    print("\n   Open the .html file in your browser to view the report.")
    if export_csv_flag:
        print(f"   CSV files are in the '{out_dir}' folder.")

if __name__ == "__main__":
    main()