import pandas as pd
import re
from datetime import timedelta

EXCLUDED_TOP_TAGS = {"GOLD", "SILVER", "BRONZE"}


def load_csv(filepath: str) -> pd.DataFrame:
    df = pd.read_csv(filepath, dtype={"Ticket ID": str})

    for col in ("Created time", "Resolved time", "Closed time"):
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce")

    # Newer Freshdesk exports drop the "Email" column and instead place the
    # requester's email address in the "Contact ID" column. Map it across so
    # the rest of the pipeline (email-domain filters, previews, etc.) keeps
    # working regardless of which export format the user uploads.
    if "Email" not in df.columns:
        if "Contact ID" in df.columns:
            df["Email"] = df["Contact ID"]
        else:
            df["Email"] = ""

    text_cols = (
        "Tags", "Type", "Group", "Email", "Agent",
        "Priority", "Status", "Subject", "Full name",
    )
    for col in text_cols:
        if col in df.columns:
            df[col] = df[col].fillna("").astype(str)
        else:
            df[col] = ""

    df["_response_td"] = df["First response time (in hrs)"].apply(_parse_duration)
    df["_resolution_td"] = df["Resolution time (in hrs)"].apply(_parse_duration)

    df["_tags_list"] = df["Tags"].apply(
        lambda t: [x.strip() for x in t.split(",") if x.strip()]
    )

    df = df[df["Agent"] != "No Agent"].reset_index(drop=True)

    return df


_DURATION_RE = re.compile(r"(\d+):(\d{2}):(\d{2})")


def _parse_duration(val) -> timedelta | None:
    if pd.isna(val):
        return None
    m = _DURATION_RE.search(str(val))
    if not m:
        return None
    return timedelta(
        hours=int(m.group(1)), minutes=int(m.group(2)), seconds=int(m.group(3))
    )


def get_filter_options(df: pd.DataFrame) -> dict:
    all_tags = set()
    for tags in df["_tags_list"]:
        all_tags.update(tags)
    all_tags.discard("")

    all_domains = set()
    for email in df["Email"]:
        if "@" in email:
            domain = "@" + email.split("@", 1)[1].strip().lower()
            all_domains.add(domain)

    return {
        "tags": sorted(all_tags),
        "types": sorted(df["Type"].unique().tolist()),
        "groups": sorted(df["Group"].unique().tolist()),
        "email_domains": sorted(all_domains),
    }


def apply_filters(
    df: pd.DataFrame,
    tags: list[str] | None = None,
    types: list[str] | None = None,
    groups: list[str] | None = None,
    email_domains: list[str] | None = None,
    subject_contains: list[str] | None = None,
    tags_mode: str = "exclude",
    types_mode: str = "exclude",
    groups_mode: str = "exclude",
    email_domains_mode: str = "exclude",
    subject_contains_mode: str = "exclude",
) -> pd.DataFrame:
    filtered = df.copy()

    if tags:
        tag_set = set(tags)
        if tags_mode == "include":
            mask = filtered["_tags_list"].apply(lambda t: bool(tag_set & set(t)))
        else:
            mask = filtered["_tags_list"].apply(lambda t: not bool(tag_set & set(t)))
        filtered = filtered[mask]

    if types:
        if types_mode == "include":
            filtered = filtered[filtered["Type"].isin(types)]
        else:
            filtered = filtered[~filtered["Type"].isin(types)]

    if groups:
        if groups_mode == "include":
            filtered = filtered[filtered["Group"].isin(groups)]
        else:
            filtered = filtered[~filtered["Group"].isin(groups)]

    if email_domains:
        patterns = [d.lower() for d in email_domains]
        match_mask = filtered["Email"].str.lower().apply(
            lambda e: any(p in e for p in patterns)
        )
        if email_domains_mode == "include":
            filtered = filtered[match_mask]
        else:
            filtered = filtered[~match_mask]

    if subject_contains:
        keywords = [kw.lower().strip() for kw in subject_contains if kw.strip()]
        if keywords:
            subject_lower = filtered["Subject"].str.lower()
            match_mask = subject_lower.apply(
                lambda s: any(kw in s for kw in keywords)
            )
            if subject_contains_mode == "include":
                filtered = filtered[match_mask]
            else:
                filtered = filtered[~match_mask]

    return filtered


def compute_stats(df: pd.DataFrame) -> dict:
    response_times = df["_response_td"].dropna()
    resolution_times = df["_resolution_td"].dropna()

    nonzero_response = response_times[response_times > timedelta(0)]
    nonzero_resolution = resolution_times[resolution_times > timedelta(0)]

    avg_response = (
        _format_td(pd.Series(nonzero_response).mean())
        if len(nonzero_response) > 0
        else "N/A"
    )
    avg_resolution = (
        _format_td(pd.Series(nonzero_resolution).mean())
        if len(nonzero_resolution) > 0
        else "N/A"
    )

    status_counts = df["Status"].value_counts().to_dict()
    priority_counts = df["Priority"].value_counts().to_dict()
    group_counts = df["Group"].value_counts().to_dict()
    type_counts = df["Type"].value_counts().to_dict()

    all_tags_flat = []
    for tags in df["_tags_list"]:
        all_tags_flat.extend(tags)
    tag_series = pd.Series(all_tags_flat)
    tag_counts = tag_series.value_counts()
    tag_counts = tag_counts[~tag_counts.index.isin(EXCLUDED_TOP_TAGS)]
    top_tags = tag_counts.head(10).to_dict() if len(tag_counts) > 0 else {}

    agent_counts = df["Agent"].value_counts().to_dict()

    avg_resolution_by_type = {}
    for ticket_type, group_df in df.groupby("Type"):
        nonzero = group_df["_resolution_td"].dropna()
        nonzero = nonzero[nonzero > timedelta(0)]
        if len(nonzero) > 0:
            avg_resolution_by_type[ticket_type or "(blank)"] = {
                "avg": _format_td(pd.Series(nonzero).mean()),
                "count": len(group_df),
            }

    incident_tag_targets = ["UNSUPPORTED-WAN", "POWER-OUTAGE", "ISP-OUTAGE"]
    incident_tag_counts = {}
    for tag in incident_tag_targets:
        mask = df["_tags_list"].apply(lambda tags, t=tag: t in tags)
        matched = df[mask]
        count = len(matched)
        nonzero_res = matched["_resolution_td"].dropna()
        nonzero_res = nonzero_res[nonzero_res > timedelta(0)]
        avg_res = _format_td(pd.Series(nonzero_res).mean()) if len(nonzero_res) > 0 else "N/A"
        incident_tag_counts[tag] = {"count": int(count), "avg_resolution": avg_res}

    combo_mask = df["_tags_list"].apply(
        lambda tags: "ISP-OUTAGE" in tags and "UNSUPPORTED-WAN" in tags
    )
    combo_matched = df[combo_mask]
    combo_nonzero = combo_matched["_resolution_td"].dropna()
    combo_nonzero = combo_nonzero[combo_nonzero > timedelta(0)]
    incident_tag_counts["ISP-OUTAGE + UNSUPPORTED-WAN"] = {
        "count": int(len(combo_matched)),
        "avg_resolution": _format_td(pd.Series(combo_nonzero).mean()) if len(combo_nonzero) > 0 else "N/A",
    }

    return {
        "total_tickets": len(df),
        "avg_response_time": avg_response,
        "avg_resolution_time": avg_resolution,
        "status_counts": status_counts,
        "priority_counts": priority_counts,
        "group_counts": group_counts,
        "type_counts": type_counts,
        "top_tags": top_tags,
        "agent_counts": agent_counts,
        "avg_resolution_by_type": avg_resolution_by_type,
        "incident_tag_counts": incident_tag_counts,
    }


def df_to_preview(df: pd.DataFrame, limit: int = 50) -> list[dict]:
    preview = df.head(limit).copy()
    cols = [
        "Ticket ID", "Subject", "Status", "Priority", "Type",
        "Agent", "Group", "Created time", "Resolved time",
        "First response time (in hrs)", "Resolution time (in hrs)",
        "Tags", "Full name", "Email",
    ]
    existing = [c for c in cols if c in preview.columns]
    preview = preview[existing]

    for col in ("Created time", "Resolved time", "Closed time"):
        if col in preview.columns:
            preview[col] = preview[col].dt.strftime("%Y-%m-%d %H:%M").fillna("")

    return preview.fillna("").to_dict(orient="records")


def _format_td(td) -> str:
    if pd.isna(td):
        return "N/A"
    total_seconds = int(td.total_seconds())
    hours, remainder = divmod(abs(total_seconds), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
