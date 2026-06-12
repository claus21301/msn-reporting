#!/usr/bin/env python3
"""
freshdesk_reclassify.py
-----------------------
Reclassifies misidentified 'Incident' tickets in Freshdesk to 'Support General'
using a two-stage pipeline:

  STAGE 1 — Rule-based (fast, deterministic)
    Tags: POWER-OUTAGE, ISP-OUTAGE, UNSUPPORTED-WAN  → not our responsibility
    Subject keywords: secondary link offline, generator, load shedding, ESKOM/ZESA

  STAGE 2 — LLM via Ollama (smart, context-aware)
    Remaining ambiguous incidents are sent to your local Ollama model.
    The LLM classifies each ticket as 'responsible' or 'not_responsible' and
    gives a confidence score and a brief reason.

Results are cached so you can interrupt and resume without re-processing.

Usage:
  python3 freshdesk_reclassify.py --csv auditing.csv [--dry-run] [--llm-only] [--no-llm]
  python3 freshdesk_reclassify.py --csv auditing.csv --dry-run   # safe preview

Options:
  --dry-run     Analyse everything but make zero Freshdesk API calls
  --no-llm      Skip Stage 2 (rules only)
  --llm-only    Skip Stage 1 and run ALL incidents through LLM
  --model       Ollama model name (default: deepseek-r1:8b)
  --ollama-url  Ollama base URL (default: http://localhost:11434)
  --confidence  Minimum LLM confidence to auto-reclassify: high|medium (default: medium)

Requirements:
  pip install requests
"""

import csv
import json
import re
import time
import logging
import argparse
import os
import sys
from datetime import datetime
import requests
from requests.auth import HTTPBasicAuth

# ─── CONFIG ──────────────────────────────────────────────────────────────────
FRESHDESK_DOMAIN  = "myskynetworks.freshdesk.com"
API_KEY           = "w1Y3H2HiltlxFMCStoZQ"
NEW_TYPE          = "Support General"

OLLAMA_URL        = "http://localhost:11434"
OLLAMA_MODEL      = "deepseek-r1:8b"
MIN_CONFIDENCE    = "medium"          # minimum LLM confidence to act on

# Freshdesk rate limit — conservative 40 req/min
RATE_LIMIT_SLEEP  = 1.5
RETRY_ATTEMPTS    = 3
RETRY_BACKOFF     = 10

# ─── RULE-BASED: TAG FLAGS ────────────────────────────────────────────────────
NON_RESPONSIBLE_TAGS = [
    "POWER-OUTAGE",
    "ISP-OUTAGE",
    "UNSUPPORTED-WAN",
]

# ─── RULE-BASED: SUBJECT FLAGS ────────────────────────────────────────────────
SUBJECT_KEYWORDS = {
    # Secondary / unsupported links
    "SECONDARY LINK REPORTING OFFLINE":          "secondary-link-offline",
    "SECONDARY LINK OFFLINE":                    "secondary-link-offline",
    "SECONDARY FIBRE LINK REPORTING OFFLINE":    "secondary-link-offline",
    "SECONDARY FIBRE LINK OFFLINE":              "secondary-link-offline",
    "SECONDARY FIBER LINK REPORTING OFFLINE":    "secondary-link-offline",
    "SECONDARY FIBER LINK OFFLINE":              "secondary-link-offline",
    "SECONDARY LTE LINK REPORTING OFFLINE":      "secondary-link-offline",
    "SECONDARY WIRELESS LINK REPORTING OFFLINE": "secondary-link-offline",
    "SECONDARY LINK":                            "secondary-link-offline",
    # Power / utility
    "LOAD SHEDDING":                             "load-shedding",
    "LOADSHEDDING":                              "load-shedding",
    "LOAD-SHEDDING":                             "load-shedding",
    "ESKOM":                                     "eskom-power",
    "ZESA":                                      "zesa-power",
    "GENERATOR REPORTING OFFLINE":               "generator-offline",
    "UPS AND GENERATOR REPORTING OFFLINE":       "generator-offline",
    "POWER OUTAGE":                              "power-outage",
    "SUBSTATION FAILURE":                        "power-outage",
    "UPS DOWN":                                  "power-outage",
    "UPS REPORTING OFFLINE":                     "power-outage",
    # ISP-level
    "INTERNET OUTAGE":                           "internet-outage",
    "ISP OUTAGE":                                "isp-outage",
    # User error / service requests (not incidents)
    "CONNECT PRINTER":                           "user-error",
    "PRINTER OFFLINE":                           "user-error",
    "PRINTER IP":                                "user-error",
    "PRINTER PORTS":                             "user-error",
    "PRINTER ACCESS":                            "user-error",
    "PORT ENABLEMENT":                           "service-request",
    "TEMP SSID":                                 "service-request",
    "IP RESERVATION":                            "service-request",
    "DEVICE LIMIT":                              "user-error",
    "QMS CONFIGURATION":                         "service-request",
    "CCTV CONFIGURATION":                        "service-request",
    "AP UPGRADES":                               "service-request",
    "ACCESS CONTROL READER":                     "service-request",
    "POS TILLS":                                 "service-request",
    "DHCP RESERVATION":                          "service-request",
    "ENABLE BACKUP SSID":                        "service-request",
    "ENABLE ZAMBEZI":                            "service-request",
    "UPDATE BOZ VPN PSK":                        "service-request",
    "ACL ALLOW RULE":                            "service-request",
    "NAT RULES":                                 "service-request",
    "WHITELISTING OF MAC":                       "service-request",
    "KUDU REQUEST":                              "service-request",
    "DISABLE SIP ALG":                           "service-request",
    "FORTIGATE VULNERABILITY CHECK":             "service-request",
    "BI-ANNUAL BACKUP LINE TESTS":               "service-request",
    "CLEARPASS GUEST DEVICE LIMIT":              "user-error",
    "TRUENAV PRINTER ACCESS":                    "service-request",
    "NETWORK CERTIFICATE NOT PUSHING":           "service-request",
    "FORTIGATE VPN ACCESS NOT WORKING":          "service-request",
    "ENABLE SSH ACCESS":                         "service-request",
    "BANDWIDTH RESTRICTIONS":                    "service-request",
    "GATEWAY CHANGES FOR NETSKOPE":              "service-request",
    "ADDITIONAL ROUTES FOR AZURE":               "service-request",
    "ZAMBEZI BACKUP WIFI":                       "service-request",
    "BACKUP WIFI SSID":                          "service-request",
    # Automated / spam (not incidents)
    "FORTINET SECURITY SERVICES WILL BE EXPIRING": "automated-email",
    "HOW WOULD YOU RATE":                        "automated-email",
    "REACTION DAILY DIGEST":                     "automated-email",
    "MAIL DELIVERY FAILED":                      "automated-email",
}

# ─── RULE-BASED: REGEX PATTERNS ─────────────────────────────────────────────
NOT_INCIDENT_PATTERNS = [
    (re.compile(r"^TICKET CLOSED", re.IGNORECASE),          "ticket-closed-echo"),
    (re.compile(r"^RECALL:", re.IGNORECASE),                 "recall-email"),
    (re.compile(r"^REQUEST #\d+.*HOW WOULD YOU RATE", re.IGNORECASE), "satisfaction-survey"),
    (re.compile(r"^REACTION DAILY DIGEST", re.IGNORECASE),   "automated-digest"),
    (re.compile(r"FMT\d+:\s*NETWORK IMPACT NOTIFICATION", re.IGNORECASE), "fmt-isp-notification"),
    (re.compile(r"^RE:.*\[MUKURU SUPPORT\]", re.IGNORECASE), "email-reply-echo"),
    (re.compile(r"MAIL DELIVERY FAILED", re.IGNORECASE),     "bounce-email"),
    (re.compile(r"FORTINET SECURITY SERVICES WILL BE EXPIRING", re.IGNORECASE), "vendor-renewal"),
]

# ─── LLM SYSTEM PROMPT ───────────────────────────────────────────────────────
SYSTEM_PROMPT = """You are a support ticket classifier for MySky Networks, a managed network service provider.

MySky Networks IS responsible for:
- Network equipment failures (routers, switches, firewalls, access points we manage)
- Configuration errors on managed devices
- Primary WAN links on supported circuits
- VPN tunnels and SD-WAN services we provision
- Performance issues on networks we actively monitor and manage
- Software/firmware faults on equipment under our support contract

MySky Networks is NOT responsible for (these should be reclassified away from 'Incident'):
- Power outages at client sites (load shedding, ESKOM, ZESA, UPS/generator failures)
- ISP circuit outages on circuits NOT managed by MySky (third-party ISP issues)
- Unsupported WAN links (secondary links, backup links not under our support contract)
- User errors or end-user device issues
- Third-party application failures (not network-related)
- Routine automated monitoring alerts that self-resolved (ICMP ping blips)

You must respond with ONLY valid JSON — no markdown, no explanation outside the JSON.
"""

CLASSIFY_PROMPT_TEMPLATE = """Classify this support ticket. Is MySky Networks responsible for this incident?

Ticket subject: {subject}
Tags: {tags}

Respond with this exact JSON structure:
{{
  "responsible": true or false,
  "confidence": "high" or "medium" or "low",
  "reason": "one concise sentence explaining why",
  "category": "one of: network-fault | power-outage | isp-outage | unsupported-wan | user-error | monitoring-alert | third-party | ambiguous"
}}"""

# ─── LOGGING ─────────────────────────────────────────────────────────────────
timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
log_file  = f"reclassify_run_{timestamp}.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    handlers=[
        logging.FileHandler(log_file),
        logging.StreamHandler(sys.stdout),
    ]
)
log = logging.getLogger(__name__)

# ─── AUTH ────────────────────────────────────────────────────────────────────
BASE_URL = f"https://{FRESHDESK_DOMAIN}/api/v2"
AUTH     = HTTPBasicAuth(API_KEY, "X")
HEADERS  = {"Content-Type": "application/json"}

# ─── STAGE 1: RULE-BASED ─────────────────────────────────────────────────────
def check_tag_flags(tags_str: str) -> list:
    tags_upper = tags_str.upper()
    return [t for t in NON_RESPONSIBLE_TAGS if t in tags_upper]


def check_subject_flags(subject: str) -> list:
    subject_upper = subject.upper()
    return [v for k, v in SUBJECT_KEYWORDS.items() if k in subject_upper]


def check_subject_patterns(subject: str) -> list:
    """Match subject against regex patterns for non-incident emails."""
    return [label for pattern, label in NOT_INCIDENT_PATTERNS if pattern.search(subject)]


# ─── STAGE 2: LLM VIA OLLAMA ─────────────────────────────────────────────────
def check_ollama_available(ollama_url: str, model: str) -> bool:
    """Ping Ollama and verify the model is available."""
    try:
        r = requests.get(f"{ollama_url}/api/tags", timeout=5)
        if r.status_code != 200:
            return False
        models = [m["name"] for m in r.json().get("models", [])]
        if model not in models:
            log.warning(f"Model '{model}' not found in Ollama. Available: {models}")
            log.warning("Continuing anyway — Ollama may still accept it (cloud/remote model).")
        return True
    except requests.exceptions.ConnectionError:
        return False


def classify_with_llm(subject: str, tags: str, ollama_url: str, model: str) -> dict:
    """
    Ask the LLM to classify a single ticket.
    Returns a dict with keys: responsible, confidence, reason, category
    Falls back to {"responsible": None, "confidence": "low", "reason": "LLM error", "category": "ambiguous"}
    on any failure.
    """
    prompt = CLASSIFY_PROMPT_TEMPLATE.format(subject=subject, tags=tags)

    payload = {
        "model":  model,
        "stream": False,
        "messages": [
            {"role": "system",  "content": SYSTEM_PROMPT},
            {"role": "user",    "content": prompt},
        ],
        "options": {
            "temperature": 0.1,   # low temp for consistent classification
            "num_predict": 1024,  # deepseek-r1 needs room for <think> + JSON
        }
    }

    for attempt in range(1, 4):
        try:
            r = requests.post(
                f"{ollama_url}/api/chat",
                json=payload,
                timeout=60,
            )
            if r.status_code != 200:
                log.warning(f"  Ollama returned {r.status_code} (attempt {attempt})")
                time.sleep(2)
                continue

            content = r.json().get("message", {}).get("content", "").strip()

            # Strip deepseek-r1 <think>...</think> reasoning blocks
            content = re.sub(r'<think>.*?</think>', '', content, flags=re.DOTALL).strip()

            # Strip any accidental markdown fences
            if content.startswith("```"):
                content = content.split("```")[1]
                if content.startswith("json"):
                    content = content[4:]
            content = content.strip()

            result = json.loads(content)
            # Validate required keys
            assert "responsible" in result
            assert result.get("confidence") in ("high", "medium", "low")
            return result

        except json.JSONDecodeError as e:
            log.warning(f"  LLM returned non-JSON (attempt {attempt}): {e}")
            log.debug(f"  Raw content: {content[:300]}")
            time.sleep(1)
        except (KeyError, AssertionError) as e:
            log.warning(f"  LLM response missing fields (attempt {attempt}): {e}")
            time.sleep(1)
        except requests.exceptions.RequestException as e:
            log.warning(f"  Ollama request error (attempt {attempt}): {e}")
            time.sleep(3)

    return {
        "responsible": None,
        "confidence":  "low",
        "reason":      "LLM classification failed after retries",
        "category":    "ambiguous",
    }


# ─── FRESHDESK API ───────────────────────────────────────────────────────────
def update_ticket(ticket_id: str, dry_run: bool) -> dict:
    url     = f"{BASE_URL}/tickets/{ticket_id}"
    payload = {"type": NEW_TYPE}

    if dry_run:
        return {"status": "dry-run", "ticket_id": ticket_id}

    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            resp = requests.put(url, auth=AUTH, headers=HEADERS, json=payload, timeout=15)

            if resp.status_code == 200:
                return {"status": "success", "ticket_id": ticket_id}

            if resp.status_code == 429:
                retry_after = int(resp.headers.get("Retry-After", RETRY_BACKOFF))
                log.warning(f"  Rate limited. Waiting {retry_after}s (attempt {attempt})")
                time.sleep(retry_after)
                continue

            if resp.status_code in (500, 502, 503, 504):
                log.warning(f"  Server error {resp.status_code} (attempt {attempt})")
                time.sleep(RETRY_BACKOFF)
                continue

            return {
                "status":    "error",
                "ticket_id": ticket_id,
                "http_code": resp.status_code,
                "response":  resp.text[:300],
            }

        except requests.exceptions.RequestException as e:
            log.warning(f"  Request exception (attempt {attempt}): {e}")
            time.sleep(RETRY_BACKOFF)

    return {"status": "failed_after_retries", "ticket_id": ticket_id}


# ─── MAIN ────────────────────────────────────────────────────────────────────
def run(args):
    log.info("=" * 65)
    log.info(f"  Freshdesk Reclassify  —  {FRESHDESK_DOMAIN}")
    log.info(f"  Mode    : {'DRY RUN (no Freshdesk changes)' if args.dry_run else 'LIVE'}")
    log.info(f"  LLM     : {'disabled (--no-llm)' if args.no_llm else args.model}")
    log.info(f"  Min conf: {args.confidence}")
    log.info("=" * 65)

    # ── Load CSV ──────────────────────────────────────────────────────────────
    rows = []
    with open(args.csv, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)
    log.info(f"Loaded {len(rows)} tickets from {args.csv}")

    all_incidents = [r for r in rows if r.get("Type", "").strip() == "Incident"]
    log.info(f"Incident tickets : {len(all_incidents)}")

    # ── Stage 1: Rule-based ──────────────────────────────────────────────────
    rule_flagged   = []   # definitely not our incident
    llm_candidates = []   # need LLM review

    if not args.llm_only:
        for r in all_incidents:
            tf = check_tag_flags(r.get("Tags", ""))
            sf = check_subject_flags(r.get("Subject", ""))
            sp = check_subject_patterns(r.get("Subject", ""))
            all_flags = tf + sf + sp
            if all_flags:
                rule_flagged.append({
                    "ticket_id":     r["Ticket ID"].strip(),
                    "subject":       r["Subject"].strip(),
                    "tags":          r["Tags"].strip(),
                    "stage":         "rules",
                    "rule_flags":    all_flags,
                    "llm_result":    None,
                    "action":        "reclassify",
                    "reason":        "Rule match: " + ", ".join(all_flags),
                })
            else:
                llm_candidates.append(r)
    else:
        llm_candidates = all_incidents

    log.info(f"Stage 1 (rules)  : {len(rule_flagged)} flagged, {len(llm_candidates)} sent to LLM")

    # ── Stage 2: LLM ─────────────────────────────────────────────────────────
    llm_flagged   = []
    llm_kept      = []
    llm_uncertain = []

    CONF_ORDER = {"high": 3, "medium": 2, "low": 1}
    min_conf_val = CONF_ORDER[args.confidence]

    if not args.no_llm and llm_candidates:
        # Check Ollama availability
        if not check_ollama_available(args.ollama_url, args.model):
            log.error(
                f"Cannot reach Ollama at {args.ollama_url}. "
                "Is it running? Try: ollama serve\n"
                "Falling back to rules-only mode."
            )
        else:
            log.info(f"Ollama ready. Classifying {len(llm_candidates)} tickets with {args.model} ...")
            log.info("(This may take a while — ~2-5s per ticket)")

            # Load LLM cache (allows safe interruption + resume)
            cache_file = "llm_cache.json"
            llm_cache  = {}
            if os.path.exists(cache_file):
                with open(cache_file) as f:
                    llm_cache = json.load(f)
                log.info(f"Loaded {len(llm_cache)} cached LLM results from {cache_file}")

            for i, r in enumerate(llm_candidates, 1):
                tid     = r["Ticket ID"].strip()
                subject = r["Subject"].strip()
                tags    = r["Tags"].strip()
                cache_key = f"{tid}_{subject[:30]}"

                if cache_key in llm_cache:
                    llm_result = llm_cache[cache_key]
                    log.info(f"[LLM {i:>4}/{len(llm_candidates)}] #{tid}  CACHED → responsible={llm_result['responsible']} ({llm_result['confidence']})")
                else:
                    log.info(f"[LLM {i:>4}/{len(llm_candidates)}] #{tid}  {subject[:55]}")
                    llm_result = classify_with_llm(subject, tags, args.ollama_url, args.model)
                    llm_cache[cache_key] = llm_result
                    # Save cache after every call
                    with open(cache_file, "w") as f:
                        json.dump(llm_cache, f)
                    log.info(f"  → responsible={llm_result['responsible']} ({llm_result['confidence']}) | {llm_result['reason'][:70]}")

                ticket_record = {
                    "ticket_id":  tid,
                    "subject":    subject,
                    "tags":       tags,
                    "stage":      "llm",
                    "rule_flags": [],
                    "llm_result": llm_result,
                }

                conf_val = CONF_ORDER.get(llm_result.get("confidence", "low"), 0)

                if llm_result.get("responsible") is False and conf_val >= min_conf_val:
                    ticket_record["action"] = "reclassify"
                    ticket_record["reason"] = f"LLM ({llm_result['confidence']}): {llm_result['reason']}"
                    llm_flagged.append(ticket_record)
                elif llm_result.get("responsible") is None:
                    ticket_record["action"] = "skip_llm_error"
                    ticket_record["reason"] = llm_result["reason"]
                    llm_uncertain.append(ticket_record)
                elif conf_val < min_conf_val:
                    ticket_record["action"] = "skip_low_confidence"
                    ticket_record["reason"] = f"LLM confidence too low: {llm_result.get('confidence')}"
                    llm_uncertain.append(ticket_record)
                else:
                    ticket_record["action"] = "keep_as_incident"
                    ticket_record["reason"] = f"LLM: {llm_result['reason']}"
                    llm_kept.append(ticket_record)

            log.info(f"\nStage 2 (LLM)    : {len(llm_flagged)} flagged, {len(llm_kept)} kept as incident, {len(llm_uncertain)} uncertain")

    # ── Combined reclassification list ────────────────────────────────────────
    to_reclassify = rule_flagged + llm_flagged
    log.info(f"\nTotal to reclassify: {len(to_reclassify)}")

    # Save full manifest
    manifest_file = f"reclassify_manifest_{timestamp}.json"
    with open(manifest_file, "w") as f:
        json.dump({
            "run_timestamp":   timestamp,
            "dry_run":         args.dry_run,
            "model":           args.model,
            "min_confidence":  args.confidence,
            "rule_flagged":    rule_flagged,
            "llm_flagged":     llm_flagged,
            "llm_kept":        llm_kept,
            "llm_uncertain":   llm_uncertain,
        }, f, indent=2)
    log.info(f"Manifest saved → {manifest_file}")

    # ── Freshdesk Updates ─────────────────────────────────────────────────────
    results = {"success": [], "dry_run": [], "error": [], "failed": []}

    log.info(f"\n{'─'*65}")
    log.info(f"Updating Freshdesk ({len(to_reclassify)} tickets) ...")
    log.info(f"{'─'*65}")

    for i, t in enumerate(to_reclassify, 1):
        log.info(f"[{i:>3}/{len(to_reclassify)}] #{t['ticket_id']}  [{t['stage'].upper()}]")
        log.info(f"         {t['subject'][:65]}")
        log.info(f"         Reason: {t['reason'][:80]}")

        result = update_ticket(t["ticket_id"], args.dry_run)

        if result["status"] == "success":
            results["success"].append(t["ticket_id"])
            log.info(f"         ✓ Updated → {NEW_TYPE}")
        elif result["status"] == "dry-run":
            results["dry_run"].append(t["ticket_id"])
            log.info(f"         ~ DRY RUN (would update → {NEW_TYPE})")
        elif result["status"] == "error":
            results["error"].append({"id": t["ticket_id"], "detail": result})
            log.error(f"         ✗ HTTP {result.get('http_code')} : {result.get('response','')}")
        else:
            results["failed"].append(t["ticket_id"])
            log.error(f"         ✗ Failed after retries")

        if not args.dry_run:
            time.sleep(RATE_LIMIT_SLEEP)

    # ── Summary ───────────────────────────────────────────────────────────────
    log.info("")
    log.info("=" * 65)
    log.info("SUMMARY")
    log.info("=" * 65)
    log.info(f"  Total incidents in CSV          : {len(all_incidents)}")
    log.info(f"  Flagged by rules (Stage 1)      : {len(rule_flagged)}")
    log.info(f"  Flagged by LLM   (Stage 2)      : {len(llm_flagged)}")
    log.info(f"  Kept as incident (LLM said yes) : {len(llm_kept)}")
    log.info(f"  Uncertain / skipped             : {len(llm_uncertain)}")
    log.info(f"  ─────────────────────────────────")
    if args.dry_run:
        log.info(f"  Would reclassify                : {len(results['dry_run'])} tickets")
    else:
        log.info(f"  Successfully updated            : {len(results['success'])} tickets")
        log.info(f"  Errors                          : {len(results['error'])} tickets")
        log.info(f"  Failed (retries)                : {len(results['failed'])} tickets")
    log.info("")
    log.info(f"  Log file  → {log_file}")
    log.info(f"  Manifest  → {manifest_file}")

    results_file = f"reclassify_results_{timestamp}.json"
    with open(results_file, "w") as f:
        json.dump(results, f, indent=2)
    log.info(f"  Results   → {results_file}")

    # ── Export updated CSV for Flask report app ──────────────────────────────
    reclassified_ids = {}
    for t in to_reclassify:
        reclassified_ids[t["ticket_id"]] = t["reason"]

    csv_base = os.path.splitext(os.path.basename(args.csv))[0]
    output_csv = f"{csv_base}_reclassified_{timestamp}.csv"

    fieldnames = list(rows[0].keys()) + ["Reclassify Reason"]
    with open(output_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            tid = row["Ticket ID"].strip()
            out = dict(row)
            if tid in reclassified_ids:
                out["Type"] = NEW_TYPE
                out["Reclassify Reason"] = reclassified_ids[tid]
            else:
                out["Reclassify Reason"] = ""
            writer.writerow(out)

    log.info(f"  CSV out   → {output_csv}")
    log.info("=" * 65)


# ─── ENTRY POINT ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Reclassify Freshdesk incidents using rules + Ollama LLM"
    )
    parser.add_argument("--csv",         default="auditing.csv",             help="Path to Freshdesk CSV export")
    parser.add_argument("--dry-run",     action="store_true",                help="Preview only — no Freshdesk updates")
    parser.add_argument("--no-llm",      action="store_true",                help="Rules only, skip LLM stage")
    parser.add_argument("--llm-only",    action="store_true",                help="Send all incidents to LLM (skip rules)")
    parser.add_argument("--model",       default=OLLAMA_MODEL,               help=f"Ollama model (default: {OLLAMA_MODEL})")
    parser.add_argument("--ollama-url",  default=OLLAMA_URL,                 help=f"Ollama URL (default: {OLLAMA_URL})")
    parser.add_argument("--confidence",  default=MIN_CONFIDENCE,
                        choices=["high", "medium"],
                        help="Minimum LLM confidence to reclassify (default: medium)")
    args = parser.parse_args()

    if not os.path.exists(args.csv):
        log.error(f"CSV not found: {args.csv}")
        sys.exit(1)

    if args.llm_only and args.no_llm:
        log.error("--llm-only and --no-llm are mutually exclusive.")
        sys.exit(1)

    run(args)
