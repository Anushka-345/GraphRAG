import html
import json
import os
from datetime import date, timedelta

import pandas as pd
import requests
import streamlit as st

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:18000").rstrip("/")
API_BROWSER_URL = os.getenv("API_BROWSER_URL", API_BASE_URL).rstrip("/")
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "20"))
NAVIGATION = [
    "Overview",
    "AI Research Chat",
    "Company Intelligence",
    "Knowledge Graph Explorer",
    "Financial Reports",
    "Company Comparison",
    "Financial Analytics",
    "Risk Intelligence",
    "My Documents",
    "Conversation History",
    "Settings",
]
WIDGET_NAMES = {
    "kpis": "Key metrics",
    "financial_trends": "Financial analytics",
    "company_intelligence": "Company intelligence",
    "graph": "Knowledge graph",
    "documents": "Document processing",
    "activity": "Recent activity",
    "insights": "Evidence-backed insights",
}

st.set_page_config(
    page_title="Financial Intelligence",
    page_icon="◈",
    layout="wide",
    initial_sidebar_state="expanded",
)


def apply_theme(theme: str) -> None:
    if theme == "light":
        background, surface, card, text, muted, border = (
            "#f3f5fb",
            "#ffffff",
            "#ffffff",
            "#8a6d00",
            "#64748b",
            "#e2e8f0",
        )
    else:
        background, surface, card, text, muted, border = (
            "#0b1020",
            "#111827",
            "#172033",
            "#d4af37",
            "#94a3b8",
            "#26334a",
        )
    st.markdown(
        f"""
        <style>
        :root {{ color-scheme: {"light" if theme == "light" else "dark"}; }}
        .stApp {{ background: {background}; color: {text}; }}
        [data-testid="stHeader"] {{ background: {background}; }}
        [data-testid="stSidebar"] {{ background: {surface}; border-right: 1px solid {border}; }}
        [data-testid="stSidebar"] button {{ text-align:left; }}
        [data-testid="stMetric"] {{ background:{card}; border:1px solid {border};
          padding:16px 18px; border-radius:14px; min-height:115px; }}
        [data-testid="stMetricLabel"] {{ color:{muted}; }}
        div[data-testid="stVerticalBlockBorderWrapper"] {{ border-radius:16px; }}
        .hero {{ padding:22px 24px; border:1px solid {border}; border-radius:18px;
          background:linear-gradient(120deg,{card}, {surface}); margin-bottom:16px; }}
        .eyebrow {{ color:{text}; text-transform:uppercase; letter-spacing:.12em;
          font-size:.72rem; font-weight:700; }}
        .muted {{ color:{muted}; }}
        .pill {{ display:inline-block; border:1px solid {border}; border-radius:999px;
          padding:4px 10px; color:{muted}; font-size:.78rem; margin-right:6px; }}
        div.stButton > button, div.stLinkButton > a {{ border-radius:10px; }}
        .block-container {{ padding-top:1.4rem; padding-bottom:3rem; max-width:1500px; }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def browser_cookies() -> dict[str, str]:
    try:
        return dict(st.context.cookies)
    except (AttributeError, RuntimeError):
        return {}


COOKIE_JAR = browser_cookies()


def api_request(
    method: str,
    path: str,
    *,
    csrf: str | None = None,
    timeout: int = 20,
    **kwargs,
) -> requests.Response:
    headers = dict(kwargs.pop("headers", {}))
    if csrf:
        headers["X-CSRF-Token"] = csrf
    return requests.request(
        method,
        f"{API_BASE_URL}{path}",
        cookies=COOKIE_JAR,
        headers=headers,
        timeout=timeout,
        **kwargs,
    )


def api_json(method: str, path: str, *, csrf: str | None = None, **kwargs) -> dict:
    response = api_request(method, path, csrf=csrf, **kwargs)
    response.raise_for_status()
    return response.json() if response.content else {}


def show_api_error(label: str, exc: requests.RequestException) -> None:
    response = getattr(exc, "response", None)
    detail = "The API could not complete this request."
    if response is not None:
        try:
            detail = response.json().get("detail", detail)
        except (ValueError, requests.JSONDecodeError):
            detail = response.text[:300] or detail
    st.error(f"{label}: {detail}")


def load_data(method: str, path: str, *, params: dict | None = None) -> dict | None:
    try:
        return api_json(method, path, params=params)
    except requests.RequestException as exc:
        show_api_error("Dashboard data is temporarily unavailable", exc)
        return None


def navigate(page: str) -> None:
    st.session_state["page"] = page


def fmt_number(value, decimals: int = 0) -> str:
    if value is None:
        return "—"
    try:
        number = float(value)
    except (ValueError, TypeError):
        return "—"
    return f"{number:,.{decimals}f}"


def period_label(value) -> str:
    return str(value) if value else "Reporting period unavailable"


def source_label(source: dict) -> str:
    name = source.get("source_name") or "Source unavailable"
    if source.get("page_number"):
        return f"{name}, p. {source['page_number']}"
    if source.get("sheet_name"):
        location = f", {source['sheet_name']}"
        if source.get("row_number"):
            location += f", row {source['row_number']}"
        return name + location
    if source.get("row_number"):
        return f"{name}, row {source['row_number']}"
    return name


def safe_dot_label(value: str) -> str:
    return json.dumps(str(value)[:100])


def graph_dot(graph: dict) -> str:
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    lines = [
        "graph financial_graph {",
        '  graph [bgcolor="transparent", overlap=false];',
        '  node [style=filled, fontname="Arial", fontsize=10, color="#334155", fontcolor="#d4af37"];',
    ]
    color_by_type = {
        "chunk": "#475569",
        "entity": "#6366f1",
        "company": "#06b6d4",
        "investor": "#10b981",
        "person": "#f59e0b",
        "financialfact": "#8b5cf6",
    }
    known = set()
    for node in nodes:
        node_id = str(node.get("id", ""))
        if not node_id:
            continue
        safe_id = "n" + str(abs(hash(node_id)))
        known.add(node_id)
        color = color_by_type.get(str(node.get("type", "")).lower(), "#6366f1")
        lines.append(
            f"  {safe_id} [label={safe_dot_label(node.get('label') or node_id)}, fillcolor={safe_dot_label(color)}];"
        )
    for edge in edges:
        source, target = str(edge.get("source", "")), str(edge.get("target", ""))
        if source in known and target in known:
            lines.append(f"  n{abs(hash(source))} -- n{abs(hash(target))};")
    lines.append("}")
    return "\n".join(lines)


def render_kpis(stats: dict, admin: bool) -> None:
    entries = [
        (
            "Companies analyzed",
            stats.get("companies"),
            "Distinct companies in your indexed sources",
            "Company Intelligence",
        ),
        (
            "Financial documents",
            stats.get("documents"),
            "Documents and recorded failed uploads",
            "My Documents",
        ),
        (
            "Knowledge graph entities",
            stats.get("entities"),
            "Companies, people, investors and metrics",
            "Knowledge Graph Explorer",
        ),
        (
            "AI research queries",
            stats.get("queries"),
            f"{fmt_number(stats.get('queries_today'))} today",
            "Conversation History",
        ),
        (
            "Graph relationships",
            stats.get("graph_relationships"),
            "Source-linked entity and fact links",
            "Knowledge Graph Explorer",
        ),
        (
            "Document success rate",
            f"{fmt_number(stats.get('document_success_rate'), 1)}%"
            if stats.get("document_success_rate") is not None
            else None,
            "Based on completed and failed uploads",
            "My Documents",
        ),
        (
            "Average response time",
            f"{fmt_number(stats.get('average_response_ms'))} ms"
            if stats.get("average_response_ms") is not None
            else None,
            "For research queries in this date range",
            "AI Research Chat",
        ),
    ]
    if admin:
        entries.append(
            (
                "Active users",
                stats.get("active_users"),
                "Accounts with active status",
                "Admin Console",
            )
        )
    columns = st.columns(4)
    for index, (title, value, help_text, page) in enumerate(entries):
        with columns[index % 4]:
            with st.container(border=True):
                st.caption(title)
                st.metric(title, fmt_number(value) if not isinstance(value, str) else value)
                st.caption(help_text)
                if st.button("Explore", key=f"kpi_{index}", use_container_width=True):
                    navigate(page)


def render_trends(series: list[dict]) -> None:
    if not series:
        st.info(
            "No structured financial facts are indexed yet. Upload a report or table with labeled values and reporting periods."
        )
        return
    frame = pd.DataFrame(series)
    for field in ("period", "value", "metric", "company", "symbol", "unit"):
        if field not in frame.columns:
            frame[field] = None
    frame["period"] = frame["period"].fillna("Period not specified").astype(str)
    frame["series"] = frame.apply(
        lambda row: (
            f"{row['company'] or row['symbol'] or 'Company not identified'} · "
            f"{row['metric']} · {row['unit'] or 'unit unavailable'}"
        ),
        axis=1,
    )
    conflicting = (
        frame.groupby(["period", "series"], dropna=False)["value"]
        .nunique()
        .loc[lambda values: values > 1]
        .index
    )
    if len(conflicting):
        st.warning(
            "Conflicting reported values for the same company, metric, unit, and period "
            "are excluded from the chart; inspect source evidence before comparing."
        )
        conflict_keys = set(conflicting.tolist())
        frame = frame[
            ~frame.apply(lambda row: (row["period"], row["series"]) in conflict_keys, axis=1)
        ]
    if frame.empty:
        st.info("No non-conflicting financial observations are available to chart.")
        return
    st.line_chart(
        frame.pivot_table(
            index="period", columns="series", values="value", aggfunc="first"
        ).sort_index(),
        height=320,
    )
    if frame["unit"].dropna().nunique() > 1:
        st.warning(
            "Values use multiple reported units/currencies. They are shown as reported and are not normalized."
        )
    st.download_button(
        "Export financial data (CSV)",
        frame.to_csv(index=False).encode("utf-8"),
        file_name="financial-facts.csv",
        mime="text/csv",
        key="export-financial-facts",
    )


def render_companies(companies: list[dict], *, compact: bool = False) -> None:
    if not companies:
        st.info("No companies have been identified in your indexed financial sources yet.")
        return
    rows = []
    for company in companies:
        revenue = company.get("latest_revenue") or {}
        net_income = company.get("latest_net_income") or {}
        rows.append(
            {
                "Company": company.get("name") or company.get("symbol") or "Unnamed",
                "Ticker": company.get("symbol") or "—",
                "Reporting period": period_label(company.get("latest_period")),
                "Revenue": revenue.get("value") or "—",
                "Revenue unit": revenue.get("unit") or "",
                "Net income": net_income.get("value") or "—",
                "Net income unit": net_income.get("unit") or "",
            }
        )
    st.dataframe(
        pd.DataFrame(rows[:8] if compact else rows), use_container_width=True, hide_index=True
    )


def render_insights(insights: list[dict], company_filter: str | None = None) -> None:
    visible = [
        insight
        for insight in insights
        if not company_filter or insight.get("company") == company_filter
    ]
    if not visible:
        st.info("No comparable, unambiguous financial periods are available to derive an insight.")
        return
    for insight in visible:
        change = insight.get("change_percent")
        period_pair = insight.get("periods") or []
        with st.container(border=True):
            st.markdown(f"**{html.escape(insight.get('title', 'Financial change'))}**")
            st.write(
                f"{html.escape(insight.get('company') or 'Company not identified')} · "
                f"{html.escape(insight.get('metric', '').replace('_', ' '))} "
                f"changed **{change}%** across {period_pair[0]}–{period_pair[-1]}."
            )
            st.caption("Derived from matching reported units and distinct reporting periods.")
            for source in insight.get("evidence", []):
                st.caption(f"Evidence: {source_label(source)}")


def render_documents(documents: list[dict], stats: dict) -> None:
    st.subheader("Processing overview")
    cols = st.columns(4)
    for col, label, key in zip(
        cols,
        ("Completed", "Pending", "Failed uploads", "Success rate"),
        ("completed_documents", "pending_documents", "failed_documents", "document_success_rate"),
    ):
        value = stats.get(key)
        display = (
            f"{fmt_number(value, 1)}%"
            if key == "document_success_rate" and value is not None
            else fmt_number(value)
        )
        col.metric(label, display)
    if not documents:
        st.info(
            "No successfully indexed documents are available. Upload PDF, CSV, or XLSX files to begin."
        )
        return
    rows = [
        {
            "Document": item.get("source_name") or "Untitled",
            "Type": item.get("media_type") or "Unknown",
            "Status": item.get("status") or "Unknown",
            "First indexed": item.get("created_at") or "—",
            "Last indexed": item.get("updated_at") or "—",
        }
        for item in documents
    ]
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


def run_research(csrf: str, question: str, top_k: int) -> None:
    try:
        result = api_json(
            "POST",
            "/query",
            csrf=csrf,
            json={"question": question, "top_k": top_k},
            timeout=180,
        )
    except requests.RequestException as exc:
        show_api_error("Research request failed", exc)
        return
    if result.get("insufficient_evidence"):
        st.warning("The indexed evidence is insufficient to support a complete answer.")
    if not result.get("grounding_verified"):
        st.warning("The generated answer did not pass grounding checks.")
    st.markdown(result.get("answer", ""))
    calculations = result.get("calculations", [])
    for calculation in calculations:
        st.metric(
            calculation.get("metric", "Calculation"),
            f"{calculation.get('value')}%",
            help=f"Formula: {calculation.get('formula')} · Inputs: {calculation.get('input_values')}",
        )
    for item in result.get("evidence", []):
        with st.expander(f"{item.get('evidence_id')} · {source_label(item)}"):
            st.write(item.get("excerpt", ""))
            for fact in item.get("facts", []):
                st.caption(
                    f"{fact.get('metric')}: {fact.get('value')} {fact.get('unit') or ''} · "
                    f"period {fact.get('period') or 'not specified'}"
                )


def main() -> None:
    apply_theme(st.session_state.get("theme", "dark"))
    try:
        identity_response = api_request("GET", "/auth/me", timeout=8)
    except requests.RequestException:
        st.title("Financial Intelligence")
        st.error("The authentication service is unavailable.")
        st.caption("Start the API and authentication database, then refresh this page.")
        return
    if identity_response.status_code == 401:
        st.markdown(
            '<div class="hero"><div class="eyebrow">Financial intelligence workspace</div>'
            "<h1>Research with your evidence, not assumptions.</h1>"
            "<p>Sign in to explore private company research, financial documents, and your knowledge graph.</p></div>",
            unsafe_allow_html=True,
        )
        st.link_button("Sign in", f"{API_BROWSER_URL}/auth/login-page", type="primary")
        st.link_button("Create account", f"{API_BROWSER_URL}/auth/register-page")
        st.caption("Informational research only. Not investment advice.")
        return
    if identity_response.status_code >= 400:
        st.error("Could not verify your account session. Please refresh or sign in again.")
        return
    identity = identity_response.json()
    user = identity.get("user", {})
    csrf = identity.get("csrf_token") or COOKIE_JAR.get("figr_csrf", "")
    user_role = user.get("role", "user")
    is_admin = user_role == "admin"

    pref_response = load_data("GET", "/dashboard/preferences")
    prefs = pref_response or {
        "theme": "dark",
        "range": "30d",
        "start_date": None,
        "end_date": None,
        "widgets": list(WIDGET_NAMES),
    }
    theme = st.session_state.get("theme", prefs.get("theme", "dark"))
    apply_theme(theme)
    allowed_widgets = [item for item in prefs.get("widgets", WIDGET_NAMES) if item in WIDGET_NAMES]
    if not allowed_widgets:
        allowed_widgets = list(WIDGET_NAMES)
    selected_page = st.session_state.get("page", "Overview")
    if selected_page == "Admin Console" and not is_admin:
        selected_page = "Overview"
    with st.sidebar:
        st.markdown("## ◈  FINANCIAL INTELLIGENCE")
        st.caption("Evidence-grounded company research")
        st.divider()
        for item in NAVIGATION + (["Admin Console"] if is_admin else []):
            if st.button(
                item,
                key=f"nav_{item}",
                type="primary" if selected_page == item else "secondary",
                use_container_width=True,
            ):
                navigate(item)
                st.rerun()
        st.divider()
        st.caption("INFORMATIONAL ONLY · NOT INVESTMENT ADVICE")
    selected_page = st.session_state.get("page", selected_page)

    today = date.today()
    top_left, top_center, top_right = st.columns([5, 2, 2])
    with top_left:
        st.markdown(
            f'<div class="eyebrow">Financial intelligence · {today.strftime("%A, %B %d, %Y")}</div>'
            f"<h1 style='margin:.2rem 0'>{html.escape(selected_page)}</h1>",
            unsafe_allow_html=True,
        )
    range_choice = prefs.get("range", "30d")
    with top_center:
        selected_range = st.selectbox(
            "Activity date range",
            ["7d", "30d", "90d", "12m", "custom"],
            index=["7d", "30d", "90d", "12m", "custom"].index(range_choice)
            if range_choice in ["7d", "30d", "90d", "12m", "custom"]
            else 1,
            format_func=lambda value: {
                "7d": "Last 7 days",
                "30d": "Last 30 days",
                "90d": "Last 90 days",
                "12m": "Last 12 months",
                "custom": "Custom range",
            }[value],
        )
    with top_right:
        controls = st.columns(3)
        with controls[0]:
            if st.button("↻ Refresh", use_container_width=True):
                st.rerun()
        with controls[1]:
            if st.button("◐ Theme", use_container_width=True):
                st.session_state["theme"] = "light" if theme == "dark" else "dark"
                try:
                    api_json(
                        "PUT",
                        "/dashboard/preferences",
                        csrf=csrf,
                        json={
                            "theme": st.session_state["theme"],
                            "range": selected_range,
                            "start_date": (
                                prefs.get("start_date") or (today - timedelta(days=29)).isoformat()
                            )
                            if selected_range == "custom"
                            else None,
                            "end_date": (prefs.get("end_date") or today.isoformat())
                            if selected_range == "custom"
                            else None,
                            "widgets": allowed_widgets,
                        },
                    )
                except requests.RequestException as exc:
                    show_api_error("Could not save theme preference", exc)
                st.rerun()
        with controls[2]:
            with st.popover(f"◉ {user.get('full_name', 'Profile').split()[0]}"):
                st.write(user.get("email", ""))
                st.caption(user_role.upper())
                if st.button("Profile & settings", key="profile-shortcut"):
                    navigate("Settings")
                    st.rerun()
                st.link_button("Sign out", f"{API_BROWSER_URL}/auth/logout-page")

    search_col, search_button_col, notification_col = st.columns([6, 1, 1])
    with search_col:
        global_query = st.text_input(
            "Global search",
            placeholder="Search your companies, indexed documents, and research questions…",
            label_visibility="collapsed",
            key="global-search-query",
        )
    with search_button_col:
        search_clicked = st.button("Search", type="primary", use_container_width=True)
    notifications_data = load_data("GET", "/dashboard/notifications")
    with notification_col:
        unread_count = (notifications_data or {}).get("unread", 0)
        with st.popover(f"♧ {unread_count}"):
            notices = (notifications_data or {}).get("notifications", [])
            st.caption(f"{unread_count} unread")
            if st.button("Mark all read", key="mark-all-read") and csrf:
                try:
                    api_json("POST", "/dashboard/notifications/read-all", csrf=csrf)
                    st.rerun()
                except requests.RequestException as exc:
                    show_api_error("Could not update notifications", exc)
            if not notices:
                st.info("No notifications yet.")
            for item in notices:
                st.write(f"{'● ' if not item.get('read') else ''}**{item.get('title')}**")
                st.caption(item.get("message", ""))
                st.caption(item.get("created_at", ""))
                if (
                    not item.get("read")
                    and csrf
                    and st.button("Mark read", key=f"read_{item['id']}")
                ):
                    try:
                        api_json(
                            "POST",
                            f"/dashboard/notifications/{item['id']}/read",
                            csrf=csrf,
                        )
                        st.rerun()
                    except requests.RequestException as exc:
                        show_api_error("Could not update notification", exc)
    if search_clicked and global_query.strip():
        results = load_data("GET", "/dashboard/search", params={"q": global_query.strip()})
        if results is not None:
            st.subheader(f"Search results for “{global_query.strip()}”")
            if not results.get("documents") and not results.get("conversations"):
                st.info("No matching documents or conversations were found.")
            for match in results.get("documents", []):
                with st.expander(f"Document · {source_label(match)}"):
                    st.write(match.get("excerpt", ""))
            for match in results.get("conversations", []):
                st.write(f"Research · {match.get('question')}")

    start_date, end_date = None, None
    if selected_range == "custom":
        start_col, end_col = st.columns(2)
        try:
            initial_start = (
                date.fromisoformat(prefs["start_date"])
                if prefs.get("start_date")
                else today - timedelta(days=29)
            )
            initial_end = date.fromisoformat(prefs["end_date"]) if prefs.get("end_date") else today
        except ValueError:
            initial_start, initial_end = today - timedelta(days=29), today
        start_date = start_col.date_input("From", initial_start)
        end_date = end_col.date_input("To", initial_end)
    if selected_range != prefs.get("range", "30d") or (
        selected_range == "custom"
        and (
            start_date.isoformat() != prefs.get("start_date")
            or end_date.isoformat() != prefs.get("end_date")
        )
    ):
        if st.button("Save date filter", key="save-date-filter"):
            try:
                api_json(
                    "PUT",
                    "/dashboard/preferences",
                    csrf=csrf,
                    json={
                        "theme": theme,
                        "range": selected_range,
                        "start_date": start_date.isoformat() if start_date else None,
                        "end_date": end_date.isoformat() if end_date else None,
                        "widgets": allowed_widgets,
                    },
                )
                st.success("Activity date filter saved to your account.")
                st.rerun()
            except requests.RequestException as exc:
                show_api_error("Could not save date filter", exc)
    overview_params = {"range": selected_range}
    if start_date and end_date:
        overview_params.update(start=start_date.isoformat(), end=end_date.isoformat())
    stats = load_data("GET", "/dashboard/overview", params=overview_params)
    if stats is None:
        st.info("Dashboard metrics could not be loaded. Use Refresh to try again.")
        return
    companies_data = load_data("GET", "/dashboard/companies") or {"companies": []}
    document_data = load_data("GET", "/dashboard/documents") or {"documents": []}
    activity_data = load_data("GET", "/dashboard/activity", params={"limit": 30}) or {
        "activity": []
    }
    insight_data = load_data("GET", "/dashboard/insights") or {"insights": []}
    graph_data = load_data("GET", "/dashboard/graph", params={"limit": 100}) or {
        "nodes": [],
        "edges": [],
        "statistics": {},
    }
    preference_message = ""
    if selected_range != prefs.get("range"):
        preference_message = " "
    st.caption(
        f"Data synchronized {stats.get('synced_at', '—')} · "
        f"Activity range: {stats.get('range_start', '—')} to {stats.get('range_end', '—')}"
        f"{preference_message}"
    )

    if selected_page == "Overview":
        st.markdown(
            f'<div class="hero"><div class="eyebrow">Welcome back</div>'
            f"<h2 style='margin:.2rem 0'>{html.escape(user.get('full_name', 'Researcher'))}</h2>"
            "<span class='muted'>Your financial intelligence, documents, and sourced insights in one workspace.</span></div>",
            unsafe_allow_html=True,
        )
        with st.expander("Personalize dashboard", expanded=False):
            theme_choice = st.radio(
                "Theme",
                ["dark", "light"],
                horizontal=True,
                index=0 if theme == "dark" else 1,
            )
            chosen_widgets = st.multiselect(
                "Visible dashboard widgets",
                list(WIDGET_NAMES),
                default=allowed_widgets,
                format_func=lambda item: WIDGET_NAMES[item],
            )
            if st.button("Save dashboard layout"):
                try:
                    saved = api_json(
                        "PUT",
                        "/dashboard/preferences",
                        csrf=csrf,
                        json={
                            "theme": theme_choice,
                            "range": selected_range,
                            "start_date": start_date.isoformat() if start_date else None,
                            "end_date": end_date.isoformat() if end_date else None,
                            "widgets": chosen_widgets,
                        },
                    )
                    st.session_state["theme"] = saved["theme"]
                    st.success("Dashboard preferences saved to your account.")
                    st.rerun()
                except requests.RequestException as exc:
                    show_api_error("Could not save dashboard preferences", exc)
            if st.button("Reset default layout"):
                try:
                    api_json(
                        "PUT",
                        "/dashboard/preferences",
                        csrf=csrf,
                        json={"theme": "dark", "range": "30d", "widgets": list(WIDGET_NAMES)},
                    )
                    st.session_state["theme"] = "dark"
                    st.success("Default dashboard layout restored.")
                    st.rerun()
                except requests.RequestException as exc:
                    show_api_error("Could not reset dashboard preferences", exc)

        if "kpis" in allowed_widgets:
            render_kpis(stats, is_admin)
        if "financial_trends" in allowed_widgets:
            st.subheader("Financial analytics")
            trend_data = load_data(
                "GET",
                "/dashboard/financial-trends",
                params={"metrics": "revenue,net_income,operating_income,total_assets,debt"},
            ) or {"series": []}
            render_trends(trend_data.get("series", []))
        left, right = st.columns([3, 2])
        if "company_intelligence" in allowed_widgets:
            with left:
                st.subheader("Company intelligence")
                render_companies(companies_data.get("companies", []), compact=True)
                if st.button("View all companies", key="all-companies"):
                    navigate("Company Intelligence")
        if "insights" in allowed_widgets:
            with right:
                st.subheader("Evidence-backed insights")
                available_insights = insight_data.get("insights", [])
                insight_companies = sorted(
                    {item.get("company") for item in available_insights if item.get("company")}
                )
                chosen_company = st.selectbox(
                    "Filter insights by company",
                    ["All companies", *insight_companies],
                    key="dashboard-insight-company",
                )
                render_insights(
                    available_insights[:4],
                    None if chosen_company == "All companies" else chosen_company,
                )
        left, right = st.columns(2)
        if "documents" in allowed_widgets:
            with left:
                st.subheader("Document processing")
                render_documents(document_data.get("documents", [])[:8], stats)
        if "graph" in allowed_widgets:
            with right:
                st.subheader("Knowledge graph overview")
                if graph_data.get("nodes"):
                    st.graphviz_chart(graph_dot(graph_data), use_container_width=True)
                    st.caption(
                        f"{fmt_number(stats.get('entities'))} entities · "
                        f"{fmt_number(stats.get('graph_relationships'))} relationships"
                    )
                else:
                    st.info(
                        "Your graph will appear here after an indexed report adds entities or financial facts."
                    )
                if st.button("Open graph explorer", key="full-graph"):
                    navigate("Knowledge Graph Explorer")
        if "activity" in allowed_widgets:
            st.subheader("Recent activity")
            activity_items = activity_data.get("activity", [])
            if not activity_items:
                st.info("Your uploads and research activity will appear here.")
            for item in activity_items[:8]:
                status = "Failed" if item.get("kind", "").endswith(".failed") else "Recorded"
                st.markdown(f"**{item.get('title')}** · {status}")
                st.caption(f"{item.get('summary')} · {item.get('created_at')}")
        st.subheader("Quick actions")
        action_columns = st.columns(6)
        actions = [
            ("Upload report", "Financial Reports"),
            ("Analyze company", "Company Intelligence"),
            ("Compare companies", "Company Comparison"),
            ("Ask AI assistant", "AI Research Chat"),
            ("Explore graph", "Knowledge Graph Explorer"),
            ("Create sourced report", "AI Research Chat"),
        ]
        for column, (label, target) in zip(action_columns, actions):
            if column.button(label, use_container_width=True):
                if label == "Create sourced report":
                    st.session_state["research_question"] = (
                        "Prepare a concise financial intelligence report using only my indexed "
                        "sources. Include supported financial performance, reporting periods, "
                        "risks explicitly disclosed in evidence, and source citations. State "
                        "where evidence is insufficient."
                    )
                navigate(target)
                st.rerun()

    elif selected_page == "AI Research Chat":
        st.markdown("Ask about only the financial evidence indexed in your private workspace.")
        with st.form("research-form"):
            question = st.text_area(
                "Research question",
                placeholder="What does my evidence report about revenue and profitability?",
                value=st.session_state.get("research_question", ""),
                max_chars=2000,
            )
            top_k = st.slider("Evidence passages", 1, 10, 5)
            submitted = st.form_submit_button("Research", type="primary")
        if submitted and len(question.strip()) < 3:
            st.warning("Enter a research question with at least three characters.")
        elif submitted:
            st.session_state["research_question"] = question
            with st.spinner("Retrieving and validating source evidence…"):
                run_research(csrf, question, top_k)
        st.subheader("Recent conversations")
        history = (
            load_data("GET", "/dashboard/conversations", params={"page": 1, "page_size": 5}) or {}
        )
        for item in history.get("conversations", []):
            with st.expander(item.get("question", "Research query")):
                st.markdown(item.get("answer", ""))
                for evidence_item in item.get("evidence", []):
                    st.caption(
                        f"{evidence_item.get('evidence_id')} · {source_label(evidence_item)}"
                    )

    elif selected_page == "Company Intelligence":
        st.subheader("Companies identified in your source documents")
        companies = companies_data.get("companies", [])
        search_company = st.text_input("Filter companies", placeholder="Company name or ticker")
        visible = [
            item
            for item in companies
            if search_company.casefold()
            in f"{item.get('name', '')} {item.get('symbol', '')}".casefold()
        ]
        render_companies(visible)
        if visible:
            selected_company = st.selectbox(
                "Open company analysis",
                visible,
                format_func=lambda item: (
                    f"{item.get('name') or item.get('symbol')} · {item.get('symbol') or 'ticker unavailable'}"
                ),
            )
            st.caption(
                f"Latest source-backed period: {period_label(selected_company.get('latest_period'))}. "
                "Industry and unsupported company-level metrics are not inferred."
            )
            if st.button("Compare this company"):
                st.session_state["compare_company"] = selected_company.get("name")
                navigate("Company Comparison")
        st.subheader("Reported financial trends")
        trend_data = load_data("GET", "/dashboard/financial-trends") or {"series": []}
        render_trends(trend_data.get("series", []))

    elif selected_page == "Knowledge Graph Explorer":
        st.subheader("Source-linked entities and relationships")
        st.caption(
            "The visualization is built from graph records returned by your Neo4j-backed workspace."
        )
        nodes, edges = graph_data.get("nodes", []), graph_data.get("edges", [])
        if nodes:
            st.graphviz_chart(graph_dot(graph_data), use_container_width=True)
            options = {item.get("label", item.get("id")): item for item in nodes}
            selected_label = st.selectbox("Inspect graph entity", list(options))
            selected_node = options[selected_label]
            st.json(selected_node)
            connected = [
                edge
                for edge in edges
                if edge.get("source") == selected_node.get("id")
                or edge.get("target") == selected_node.get("id")
            ]
            st.write(f"{len(connected)} connected relationship(s) in this graph snapshot.")
            if connected:
                st.dataframe(pd.DataFrame(connected), use_container_width=True, hide_index=True)
            st.download_button(
                "Export graph relationships (CSV)",
                pd.DataFrame(edges).to_csv(index=False).encode("utf-8"),
                "graph-relationships.csv",
                "text/csv",
            )
        else:
            st.info(
                "No graph relationships are available yet. Index a financial source document first."
            )
        st.metric("Entities", fmt_number(stats.get("entities")))
        st.metric("Relationships", fmt_number(stats.get("graph_relationships")))

    elif selected_page == "Financial Reports":
        st.subheader("Upload a financial report")
        uploads = st.file_uploader(
            "PDF, CSV, or Excel (.xlsx)",
            type=["pdf", "csv", "xlsx"],
            accept_multiple_files=True,
            max_upload_size=MAX_UPLOAD_MB,
            help=f"Maximum {MAX_UPLOAD_MB} MiB per file.",
        )
        if st.button("Upload and index selected reports", type="primary", disabled=not uploads):
            for upload in uploads or []:
                with st.spinner(f"Indexing {upload.name}…"):
                    try:
                        response = api_request(
                            "POST",
                            "/documents",
                            csrf=csrf,
                            files={"file": (upload.name, upload.getvalue(), upload.type)},
                            timeout=240,
                        )
                        response.raise_for_status()
                        indexed = response.json()
                        st.success(
                            f"{indexed['source_name']} indexed · {indexed['facts_extracted']} facts · "
                            f"{indexed['entities_extracted']} entities"
                        )
                    except requests.RequestException as exc:
                        show_api_error(f"Could not index {upload.name}", exc)
            st.rerun()
        st.subheader("Indexed financial reports")
        render_documents(document_data.get("documents", []), stats)

    elif selected_page == "Company Comparison":
        st.subheader("Compare source-backed financial facts")
        companies = companies_data.get("companies", [])
        chosen = st.multiselect(
            "Companies",
            companies,
            default=[
                item
                for item in companies
                if item.get("name") == st.session_state.get("compare_company")
            ][:2],
            format_func=lambda item: (
                f"{item.get('name')} ({item.get('symbol') or 'ticker unavailable'})"
            ),
        )
        metric = st.selectbox(
            "Reported metric",
            ["revenue", "net_income", "operating_income", "total_assets", "debt"],
        )
        company_keys = {str(item.get("symbol") or item.get("name")).casefold() for item in chosen}
        trend_data = load_data(
            "GET", "/dashboard/financial-trends", params={"metrics": metric}
        ) or {"series": []}
        matched = [
            item
            for item in trend_data.get("series", [])
            if str(item.get("symbol") or item.get("company") or "").casefold() in company_keys
        ]
        if len(chosen) < 2:
            st.info("Select two or more companies to compare.")
        elif not matched:
            st.info(
                f"No source-backed {metric.replace('_', ' ')} values are available for those companies."
            )
        else:
            units = {item.get("unit") for item in matched}
            if len(units) > 1:
                st.warning(
                    "Reported units differ. Values are not currency-normalized; choose a common reported unit before interpreting."
                )
            render_trends(matched)
            st.caption(
                "Only explicitly reported figures are compared. No missing values are estimated."
            )

    elif selected_page == "Financial Analytics":
        st.subheader("Reported financial analytics")
        trend_data = load_data(
            "GET",
            "/dashboard/financial-trends",
            params={"metrics": "revenue,net_income,operating_income,total_assets,debt"},
        ) or {"series": []}
        render_trends(trend_data.get("series", []))
        st.subheader("AI query analytics")
        cols = st.columns(3)
        cols[0].metric("Research queries", fmt_number(stats.get("queries")))
        cols[1].metric("Queries today", fmt_number(stats.get("queries_today")))
        cols[2].metric(
            "Average response time",
            f"{fmt_number(stats.get('average_response_ms'))} ms"
            if stats.get("average_response_ms") is not None
            else "—",
        )
        st.caption("Retrieval-mode and token-usage telemetry are not collected by this deployment.")

    elif selected_page == "Risk Intelligence":
        st.subheader("Disclosed risk evidence")
        st.info(
            "Risk-category extraction is not currently tracked by the ingestion pipeline. "
            "No risk distribution is shown rather than inferring one from unclassified text."
        )
        for insight in insight_data.get("insights", []):
            if insight.get("metric") in {"debt", "liabilities"}:
                render_insights([insight])

    elif selected_page == "My Documents":
        st.subheader("Your documents and processing outcomes")
        render_documents(document_data.get("documents", []), stats)
        failed_items = [
            item
            for item in activity_data.get("activity", [])
            if item.get("kind") == "document.failed"
        ]
        if failed_items:
            st.subheader("Failed uploads")
            for item in failed_items:
                st.error(f"{item.get('summary')} · {item.get('created_at')}")

    elif selected_page == "Conversation History":
        history = load_data(
            "GET",
            "/dashboard/conversations",
            params={"page": 1, "page_size": 50},
        ) or {"conversations": [], "total": 0}
        st.subheader(f"{history.get('total', 0)} saved research conversations")
        if not history.get("conversations"):
            st.info("Completed research sessions will be saved here.")
        for item in history.get("conversations", []):
            with st.expander(f"{item.get('question')} · {item.get('created_at')}"):
                st.markdown(item.get("answer", ""))
                st.caption(f"Response time: {fmt_number(item.get('response_ms'))} ms")
                for evidence_item in item.get("evidence", []):
                    st.caption(
                        f"{evidence_item.get('evidence_id')} · {source_label(evidence_item)}"
                    )
                if csrf and st.button("Delete conversation", key=f"delete_{item['id']}"):
                    try:
                        api_request(
                            "DELETE",
                            f"/dashboard/conversations/{item['id']}",
                            csrf=csrf,
                        ).raise_for_status()
                        st.success("Conversation deleted.")
                        st.rerun()
                    except requests.RequestException as exc:
                        show_api_error("Could not delete conversation", exc)

    elif selected_page == "Settings":
        st.subheader("Account profile")
        st.write(f"**Name:** {user.get('full_name')}")
        st.write(f"**Email:** {user.get('email')}")
        st.write(f"**Account created:** {user.get('created_at') or '—'}")
        photo_response = None
        try:
            photo_response = api_request("GET", "/auth/profile/photo")
            if photo_response.ok and photo_response.content:
                st.image(photo_response.content, width=120)
        except requests.RequestException:
            pass
        with st.form("profile-form"):
            profile_name = st.text_input("Full name", value=user.get("full_name", ""))
            profile_email = st.text_input("Email address", value=user.get("email", ""))
            profile_submit = st.form_submit_button("Save profile")
        if profile_submit:
            try:
                updated = api_json(
                    "PUT",
                    "/auth/profile",
                    csrf=csrf,
                    json={"full_name": profile_name, "email": profile_email},
                )
                st.success(updated.get("message", "Profile updated."))
                st.rerun()
            except requests.RequestException as exc:
                show_api_error("Could not update profile", exc)
        photo = st.file_uploader(
            "Profile photo (PNG or JPEG, max 2 MiB)", type=["png", "jpg", "jpeg"]
        )
        if photo and st.button("Save profile photo"):
            try:
                response = api_request(
                    "POST",
                    "/auth/profile/photo",
                    csrf=csrf,
                    files={"file": (photo.name, photo.getvalue(), photo.type)},
                )
                response.raise_for_status()
                st.success("Profile photo updated.")
                st.rerun()
            except requests.RequestException as exc:
                show_api_error("Could not update profile photo", exc)
        st.subheader("Change password")
        with st.form("password-form"):
            current_password = st.text_input("Current password", type="password")
            new_password = st.text_input("New password", type="password")
            confirm_new_password = st.text_input("Confirm new password", type="password")
            password_submit = st.form_submit_button("Update password")
        if password_submit:
            try:
                result = api_json(
                    "PUT",
                    "/auth/password",
                    csrf=csrf,
                    json={
                        "current_password": current_password,
                        "new_password": new_password,
                        "confirm_password": confirm_new_password,
                    },
                )
                st.success(result.get("message", "Password updated."))
            except requests.RequestException as exc:
                show_api_error("Could not change password", exc)
        st.link_button("Forgot password?", f"{API_BROWSER_URL}/auth/forgot-password-page")
        st.link_button("Sign out", f"{API_BROWSER_URL}/auth/logout-page")

    elif selected_page == "Admin Console" and is_admin:
        st.subheader("Administrator overview")
        admin_stats = load_data("GET", "/auth/admin/statistics") or {}
        health = load_data("GET", "/dashboard/admin/system-health") or {}
        columns = st.columns(4)
        columns[0].metric("Registered users", fmt_number(admin_stats.get("registered_users")))
        columns[1].metric("Active users", fmt_number(admin_stats.get("active_users")))
        columns[2].metric(
            "New registrations", fmt_number(admin_stats.get("new_registrations_today"))
        )
        columns[3].metric("Research requests", fmt_number(health.get("research_queries")))
        st.subheader("Service health")
        st.json(
            {
                "Neo4j": health.get("neo4j"),
                "Authentication database": health.get("authentication_database"),
                "Document processing": health.get("document_processing"),
                "Failed documents": health.get("documents_failed"),
                "Application error summaries": health.get("note"),
            }
        )
        st.subheader("Manage user access")
        users = load_data("GET", "/auth/admin/users", params={"page": 1, "page_size": 100}) or {}
        entries = users.get("users", [])
        if entries:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Name": item.get("full_name"),
                            "Email": item.get("email"),
                            "Role": item.get("role"),
                            "Status": item.get("status"),
                            "Created": item.get("created_at"),
                        }
                        for item in entries
                    ]
                ),
                use_container_width=True,
                hide_index=True,
            )
            selected_user = st.selectbox(
                "Select account",
                entries,
                format_func=lambda item: f"{item.get('full_name')} · {item.get('email')}",
            )
            new_role = st.selectbox(
                "Role", ["user", "admin"], index=0 if selected_user.get("role") == "user" else 1
            )
            new_status = st.selectbox(
                "Account status",
                ["active", "disabled"],
                index=0 if selected_user.get("status") == "active" else 1,
            )
            if st.button("Save access changes"):
                try:
                    result = api_json(
                        "PUT",
                        f"/auth/admin/users/{selected_user['id']}",
                        csrf=csrf,
                        json={"role": new_role, "status": new_status},
                    )
                    st.success(result.get("message", "User access updated."))
                    st.rerun()
                except requests.RequestException as exc:
                    show_api_error("Could not update user access", exc)
        else:
            st.info("No user accounts are available.")

    st.caption("All financial research is informational and is not investment advice.")


main()
