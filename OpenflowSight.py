from snowflake.snowpark.context import get_active_session
import streamlit as st
import pandas as pd
import altair as alt
from datetime import datetime, timedelta
import plotly.graph_objects as go
import re
from st_aggrid import AgGrid, GridOptionsBuilder, GridUpdateMode, DataReturnMode
from rapidfuzz import fuzz
from collections import Counter

# --- Page Configuration & Custom Theme ---
st.set_page_config(
    page_title="Search Telemetry",
    layout="wide",
)

# A custom, professional light theme.
custom_theme = """
<style>
    /* Main app background */
    .stApp {
        background-color: #F0F2F6;
    }
    /* Main title styling */
    h1 {
        color: #2E2A26;
    }
    /* Sub-header styling */
    h2 {
        color: #2E2A26;
    }
    /* Primary text color for readability */
    p, .st-emotion-cache-1y4p8pa, .st-emotion-cache-q82iup, .st-emotion-cache-16idsys p {
        color: #475569;
    }
    /* Container/Card styling */
    .st-emotion-cache-1r4qj8v {
        background-color: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 0.75rem;
        padding: 1.5rem !important;
        box-shadow: 0 4px 6px -1px rgb(0 0 0 / 0.1), 0 2px 4px -2px rgb(0 0 0 / 0.1);
    }
    /* Sidebar styling */
    .st-emotion-cache-1629p8f {
        background-color: #FFFFFF;
        border-right: 1px solid #E2E8F0;
    }
</style>
"""
st.markdown(custom_theme, unsafe_allow_html=True)
alt.themes.enable('default')

# --- App Header ---
st.markdown(f"""
<div style="display: flex; justify-content: center; align-items: center; text-align: center; margin-bottom: 20px;">
    <div>
        <h1 style='margin-bottom: 0; color:#2E2A26'>Openflow Sight</h1>
    </div>
</div>
""", unsafe_allow_html=True)

# --- Snowflake Connection & Caching ---
try:
    session = get_active_session()
except Exception as e:
    st.error(f"Could not get Snowflake session. Error: {e}")
    st.stop()
    
EVENTS_TABLE = 'snowflake.telemetry.events'

@st.cache_data(ttl=60)
def run_query(query: str) -> pd.DataFrame:
    try:
        df = session.sql(query).to_pandas()
        df.columns = [col.upper() for col in df.columns]
        return df
    except Exception as e:
        st.error(f"❌ **Query Error:**\n\n{str(e)}")
        with st.expander("🔍 Click to see the failed query"):
            st.code(query, language='sql')
        return pd.DataFrame()

def get_time_filter_clause(is_custom_time, minutes=None, custom_start=None, custom_end=None):
    """Generate time filter clause for SQL queries."""
    if is_custom_time and custom_start and custom_end:
        start_str = custom_start.strftime('%Y-%m-%d %H:%M:%S')
        end_str = custom_end.strftime('%Y-%m-%d %H:%M:%S')
        return f"timestamp BETWEEN '{start_str}' AND '{end_str}'"
    else:
        return f"timestamp > DATEADD(minute, -{minutes}, CURRENT_TIMESTAMP())"

# --- Helper Functions for Advanced Analysis ---
def normalize_error_message(message: str) -> str:
    """Normalize error messages by removing dynamic parts like timestamps, IDs, numbers."""
    if pd.isna(message) or not message:
        return ""
    # Remove timestamps, UUIDs, file paths, line numbers, numbers
    normalized = re.sub(r'\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}', '<TIMESTAMP>', message)
    normalized = re.sub(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', '<UUID>', normalized, flags=re.IGNORECASE)
    normalized = re.sub(r'(?:/|\\)[^\s]+\.(java|py|js|ts|go)', '<FILE>', normalized)
    normalized = re.sub(r'\bline\s+\d+\b', 'line <NUM>', normalized, flags=re.IGNORECASE)
    normalized = re.sub(r'\b\d+\b', '<NUM>', normalized)
    return normalized.strip()

def group_similar_errors(df: pd.DataFrame, similarity_threshold: int = 80) -> pd.DataFrame:
    """Group similar error messages using fuzzy matching."""
    if df.empty or 'MESSAGE' not in df.columns:
        return pd.DataFrame()
    
    # Normalize messages
    df['NORMALIZED_MSG'] = df['MESSAGE'].apply(normalize_error_message)
    
    # Group by exact normalized message first
    grouped = df.groupby('NORMALIZED_MSG').agg({
        'TIMESTAMP': ['min', 'max', 'count'],
        'PROCESSOR': lambda x: ', '.join(x.dropna().unique()[:3]),
        'MESSAGE': 'first'
    }).reset_index()
    
    grouped.columns = ['NORMALIZED_MSG', 'FIRST_SEEN', 'LAST_SEEN', 'OCCURRENCES', 'PROCESSORS', 'SAMPLE_MESSAGE']
    grouped = grouped.sort_values('OCCURRENCES', ascending=False)
    
    return grouped

def create_timeline_histogram(df: pd.DataFrame, time_bucket: str = '5min') -> go.Figure:
    """Create an interactive timeline histogram of errors."""
    if df.empty or 'TIMESTAMP' not in df.columns:
        return go.Figure()
    
    df_copy = df.copy()
    df_copy['TIMESTAMP'] = pd.to_datetime(df_copy['TIMESTAMP'])
    
    # Group by time bucket
    if time_bucket == 'custom':
        freq = '5min'
    else:
        freq_map = {'1min': '1min', '5min': '5min', '15min': '15min', '1hour': '1H', '1day': '1D'}
        freq = freq_map.get(time_bucket, '5min')
    
    time_series = df_copy.set_index('TIMESTAMP').resample(freq).size().reset_index(name='ERROR_COUNT')
    
    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=time_series['TIMESTAMP'],
        y=time_series['ERROR_COUNT'],
        marker_color='#EF4444',
        hovertemplate='<b>Time:</b> %{x}<br><b>Errors:</b> %{y}<extra></extra>'
    ))
    
    fig.update_layout(
        title='',
        xaxis_title='Time',
        yaxis_title='Error Count',
        hovermode='x unified',
        height=300,
        margin=dict(l=0, r=0, t=40, b=0),
        plot_bgcolor='rgba(0,0,0,0)',
        paper_bgcolor='rgba(0,0,0,0)',
        font=dict(color='#1E293B'),
        xaxis=dict(
            title_font=dict(color='#1E293B', size=12),
            tickfont=dict(color='#334155', size=10)
        ),
        yaxis=dict(
            title_font=dict(color='#1E293B', size=12),
            tickfont=dict(color='#334155', size=10)
        ),
        title_font=dict(color='#1E293B', size=14)
    )
    
    return fig

def create_aggrid_table(df: pd.DataFrame, height: int = 400) -> AgGrid:
    """Create an advanced AG Grid table with filtering, sorting, and export."""
    gb = GridOptionsBuilder.from_dataframe(df)
    gb.configure_default_column(
        filterable=True,
        sortable=True,
        resizable=True,
        wrapText=True,
        autoHeight=False
    )
    gb.configure_pagination(paginationAutoPageSize=False, paginationPageSize=50)
    gb.configure_side_bar()
    gb.configure_selection(selection_mode='multiple', use_checkbox=True)
    
    # Configure specific columns
    if 'TIMESTAMP' in df.columns:
        gb.configure_column('TIMESTAMP', type=['dateColumnFilter'], width=180)
    if 'MESSAGE' in df.columns:
        gb.configure_column('MESSAGE', wrapText=True, autoHeight=True, width=400)
    if 'PROCESSOR' in df.columns:
        gb.configure_column('PROCESSOR', width=200)
    
    gridOptions = gb.build()
    
    return AgGrid(
        df,
        gridOptions=gridOptions,
        update_mode=GridUpdateMode.MODEL_CHANGED,
        data_return_mode=DataReturnMode.FILTERED_AND_SORTED,
        fit_columns_on_grid_load=False,
        height=height,
        theme='streamlit',
        enable_enterprise_modules=False,
        allow_unsafe_jscode=True
    )

        
# --- Sidebar Filters ---
with st.sidebar:
    
    runtime_query = f"""
        SELECT DISTINCT resource_attributes:"k8s.namespace.name"::STRING AS RUNTIME
        FROM {EVENTS_TABLE}
        WHERE RUNTIME IS NOT NULL AND timestamp > DATEADD(hour, -24, SYSDATE())
    """
    all_runtimes_df_for_filter = run_query(runtime_query)

    show_internal_runtimes = st.toggle("Show internal runtimes", value=False)
    
    if not all_runtimes_df_for_filter.empty and 'RUNTIME' in all_runtimes_df_for_filter.columns:
        if show_internal_runtimes:
            runtimes_to_show = all_runtimes_df_for_filter['RUNTIME'].tolist()
        else:
            runtimes_to_show = [r for r in all_runtimes_df_for_filter['RUNTIME'].tolist() if r and r.startswith('runtime-')]
        
        all_runtimes_list = ['All Runtimes'] + sorted(runtimes_to_show)
        selected_runtimes = st.multiselect("Filter by Runtime(s)", options=all_runtimes_list, default=['All Runtimes'])
    else:
        st.warning("No runtimes found to filter by.")
        selected_runtimes = []

    runtime_filter_clause = ""
    if 'All Runtimes' not in selected_runtimes and selected_runtimes:
        runtime_list_str = "', '".join(selected_runtimes)
        runtime_filter_clause = f"AND resource_attributes:\"k8s.namespace.name\"::STRING IN ('{runtime_list_str}')"


if st.sidebar.button("Clear Cache"):
    st.cache_data.clear()
#==============================================================================
# Main Content: Search Telemetry
#==============================================================================

with st.container(border=True):
    
    # Default time window for initial query (24 hours)
    default_time_window_hours = 24
        
    error_runtime_query = f"""SELECT resource_attributes:"k8s.namespace.name"::STRING AS "RUNTIME", COUNT(*) AS "ERROR_COUNT"
    FROM {EVENTS_TABLE} WHERE record_type = 'LOG' AND TRY_PARSE_JSON(value):level = 'ERROR' AND timestamp > DATEADD(hour, -{default_time_window_hours}, CURRENT_TIMESTAMP()) {runtime_filter_clause}
    GROUP BY 1 HAVING "ERROR_COUNT" > 0 ORDER BY "ERROR_COUNT" DESC LIMIT 10;"""
    error_runtime_df = run_query(error_runtime_query)
    
    if not error_runtime_df.empty:
        
        # Get runtimes to analyze from sidebar filter
        runtimes_to_analyze = [r for r in error_runtime_df['RUNTIME'].tolist() if 'All Runtimes' in selected_runtimes or r in selected_runtimes]
        
        if not runtimes_to_analyze:
            st.warning("No runtimes match your sidebar filter selection. Please adjust your filters.")
        else:
            # Build runtime filter for all selected runtimes
            runtime_list_for_query = "', '".join(runtimes_to_analyze)
            runtime_filter_for_queries = f"AND resource_attributes:\"k8s.namespace.name\"::STRING IN ('{runtime_list_for_query}')"
            
            # if len(runtimes_to_analyze) > 1:
            #     st.info(f"Analyzing {len(runtimes_to_analyze)} runtimes: {', '.join(runtimes_to_analyze[:5])}{'...' if len(runtimes_to_analyze) > 5 else ''}")
            # else:
            #     st.info(f"Analyzing runtime: **{runtimes_to_analyze[0]}**")
        
        # Initialize filter clauses
        processor_filter_clause, level_filter_clause = "", ""
        
        # Initialize default time filter (matching the Time Window selectbox default of "Last 5 min")
        default_time_minutes = 5
        time_filter_clause = f"AND timestamp > DATEADD(minute, -{default_time_minutes}, CURRENT_TIMESTAMP())"
        time_window_hours = default_time_minutes / 60
        
        # Processor selection
        if runtimes_to_analyze:
            processor_error_query = f"""SELECT TRY_PARSE_JSON(value):loggerName::STRING as "PROCESSOR", COUNT(*) as "ERROR_COUNT" 
            FROM {EVENTS_TABLE}
            WHERE record_type = 'LOG' {level_filter_clause} AND timestamp > DATEADD(hour, -{time_window_hours}, CURRENT_TIMESTAMP()) 
            {runtime_filter_for_queries}
            GROUP BY 1 ORDER BY 2 DESC LIMIT 20;"""
            processor_error_df = run_query(processor_error_query)
            
            # Advanced search with regex support and log level filter on same row
            search_col1, search_col2 = st.columns([3, 1])
            
            with search_col1:
                log_search_term = st.text_input(
                    "Search Messages (supports multi-term, comma-separated):",
                    placeholder="e.g., timeout, connection"
                )
            
            with search_col2:
                log_level_filter = st.multiselect(
                    "Log Level",
                    options=["ERROR", "WARN", "INFO"],
                    default=["ERROR"],
                    help="Filter by log severity"
                )

            # Build log level filter
            if log_level_filter:
                level_list = "', '".join(log_level_filter)
                level_filter_clause = f"AND TRY_PARSE_JSON(value):level IN ('{level_list}')"

            # Search mode radio buttons (aligned left, under search bar)
            search_mode = st.radio(
                "",
                options=["Contains", "Regex", "Exact Match"],
                horizontal=True,label_visibility="collapsed"
            )
            
            # === FILTERS ROW: TIME WINDOW, PROCESSOR, TIME BUCKET ===
            fcol1, fcol2, fcol3 = st.columns([2, 2, 2])
            
            # Initialize custom datetime variables
            custom_start_datetime = None
            custom_end_datetime = None
            is_custom_time = False
            
            with fcol1:
                quick_time = st.selectbox(
                    "Time Window",
                    options=["Last 1 hour", "Last 6 hours", "Last 24 hours", "Last 7 days", "Custom"],
                    index=0,
                    help="Select time range for analysis",
                    key="time_window_select"
                )
                
                # Handle custom time window selection
                if quick_time == "Custom":
                    is_custom_time = True
                else:
                    is_custom_time = False
                    # Map time window to minutes
                    time_map = {
                        "Last 5 min": 5, 
                        "Last 15 min": 15, 
                        "Last 30 min": 30, 
                        "Last 1 hour": 60, 
                        "Last 6 hours": 360,
                        "Last 24 hours": 1440,
                        "Last 7 days": 10080
                    }
                    minutes = time_map[quick_time]
                    time_window_hours = minutes / 60
            
            with fcol2:
                time_bucket = st.selectbox(
                    "Time Bucket",
                    options=["1min", "5min", "15min", "1hour"],
                    index=1,
                    help="Aggregation interval for timeline"
                )
                            
            with fcol3:
                if not processor_error_df.empty:
                    top_processors = processor_error_df['PROCESSOR'].tolist()
                    selected_processors = st.multiselect(
                        "Filter by Processor(s)", 
                        options=top_processors,
                        help="Select one or more processors"
                    )
                    if selected_processors:
                        proc_list = "', '".join(selected_processors)
                        processor_filter_clause = f"AND TRY_PARSE_JSON(value):loggerName::STRING IN ('{proc_list}')"
            
            # Custom time picker (shown when Custom is selected)
            if is_custom_time:
                st.markdown("**Custom Time Range (UTC)**")
                time_col1, time_col2 = st.columns(2)
                
                with time_col1:
                    start_date = st.date_input("Start Date", value=datetime.utcnow() - timedelta(days=1), key="custom_start_date")
                    start_time = st.time_input("Start Time", value=datetime.utcnow().replace(hour=0, minute=0, second=0), key="custom_start_time")
                
                with time_col2:
                    end_date = st.date_input("End Date", value=datetime.utcnow(), key="custom_end_date")
                    end_time = st.time_input("End Time", value=datetime.utcnow().time(), key="custom_end_time")
                
                # Combine date and time
                custom_start_datetime = datetime.combine(start_date, start_time)
                custom_end_datetime = datetime.combine(end_date, end_time)
                
                # Validate time range
                if custom_start_datetime >= custom_end_datetime:
                    st.error("⚠️ Start time must be before end time!")
                    st.stop()
                
                # Calculate minutes for compatibility
                minutes = (custom_end_datetime - custom_start_datetime).total_seconds() / 60
                time_window_hours = minutes / 60
            
            # Time range slider (always shown, resets based on dropdown selection)
            
            # Initialize session state for time window tracking
            if 'prev_time_window' not in st.session_state:
                st.session_state.prev_time_window = quick_time
                st.session_state.prev_custom_start = None
                st.session_state.prev_custom_end = None
            
            # Check if time window changed OR if custom dates changed
            time_window_changed = st.session_state.prev_time_window != quick_time
            custom_dates_changed = False
            
            if is_custom_time and custom_start_datetime and custom_end_datetime:
                if (st.session_state.get('prev_custom_start') != custom_start_datetime or 
                    st.session_state.get('prev_custom_end') != custom_end_datetime):
                    custom_dates_changed = True
                    st.session_state.prev_custom_start = custom_start_datetime
                    st.session_state.prev_custom_end = custom_end_datetime
            elif not is_custom_time:
                # Clear custom datetime tracking when switching to preset time windows
                st.session_state.prev_custom_start = None
                st.session_state.prev_custom_end = None
            
            # Calculate bounds when time window changes or on first load
            needs_reset = time_window_changed or custom_dates_changed or 'slider_min' not in st.session_state
            
            if needs_reset:
                # Calculate new bounds based on custom or preset time window
                if is_custom_time and custom_start_datetime and custom_end_datetime:
                    max_ts = custom_end_datetime
                    min_ts = custom_start_datetime
                else:
                    max_ts = datetime.utcnow()
                    min_ts = max_ts - timedelta(minutes=minutes)
                
                st.session_state.prev_time_window = quick_time
                st.session_state.slider_min = min_ts
                st.session_state.slider_max = max_ts
                # Use the new bounds directly - no clamping needed
                current_start = min_ts
                current_end = max_ts
            else:
                # Only clamp when NOT resetting - ensure values stay within current bounds
                saved_value = st.session_state.get('slider_value', (st.session_state.slider_min, st.session_state.slider_max))
                current_start = saved_value[0]
                current_end = saved_value[1]
                
                # Clamp to bounds (in case bounds shrunk due to other reasons)
                if current_start < st.session_state.slider_min:
                    current_start = st.session_state.slider_min
                if current_end > st.session_state.slider_max:
                    current_end = st.session_state.slider_max
            
            selected_time_range = st.slider(
                "Adjust Time Range", 
                min_value=st.session_state.slider_min, 
                max_value=st.session_state.slider_max,
                value=(current_start, current_end),
                format="MM/DD/YY - hh:mm a",
                help="Drag to filter within the selected time window"
            )
            
            # Store slider value for next run
            st.session_state.slider_value = selected_time_range
            
            time_filter_clause = f"AND timestamp BETWEEN '{selected_time_range[0]}' AND '{selected_time_range[1]}'"
            
            # === BUILD QUERY BASED ON SEARCH CRITERIA ===
            search_filter = ""
            if log_search_term:
                if search_mode == "Regex":
                    search_filter = f"AND RLIKE(message, '{log_search_term}')"
                elif search_mode == "Exact Match":
                    search_filter = f"AND message = '{log_search_term}'"
                else:  # Contains (supports multi-term)
                    terms = [term.strip() for term in log_search_term.split(',')]
                    if len(terms) > 1:
                        conditions = " OR ".join([f"message ILIKE '%{term}%'" for term in terms])
                        search_filter = f"AND ({conditions})"
                    else:
                        search_filter = f"AND message ILIKE '%{log_search_term}%'"
            
            # Main error log query
            error_log_query = f"""
            SELECT timestamp, 
                   TRY_PARSE_JSON(value):loggerName::STRING as processor, 
                   TRY_PARSE_JSON(value):level::STRING as level,
                   TRY_PARSE_JSON(value):formattedMessage::STRING AS message 
            FROM {EVENTS_TABLE} 
            WHERE record_type = 'LOG' {level_filter_clause}
            {runtime_filter_for_queries}
            {processor_filter_clause} {time_filter_clause} {search_filter}
            ORDER BY timestamp DESC LIMIT 1000;"""
            
            error_log_df = run_query(error_log_query)
            
            # === DISPLAY BASED ON VIEW MODE ===
            if not error_log_df.empty:
                # === TIMELINE VIEW ===
                
                fig = create_timeline_histogram(error_log_df, time_bucket)
                st.plotly_chart(fig, use_container_width=True)
                
                # === TABS FOR DETAILED VIEWS ===
                tab1, tab2 = st.tabs(["📋 Individual Logs", "🔍 Grouped Patterns"])
                
                with tab1:
                    
                    # Calculate metrics
                    total_logs = len(error_log_df)
                    error_count = len(error_log_df[error_log_df['LEVEL'] == 'ERROR']) if 'LEVEL' in error_log_df.columns else 0
                    warning_count = len(error_log_df[error_log_df['LEVEL'] == 'WARN']) if 'LEVEL' in error_log_df.columns else 0
                    unique_processors = error_log_df['PROCESSOR'].nunique()
                    
                    # Export and Refresh buttons with metrics
                    col1, col2, col3 = st.columns([1, 1, 4])
                    with col1:
                        csv = error_log_df.to_csv(index=False)
                        runtime_label = runtimes_to_analyze[0] if len(runtimes_to_analyze) == 1 else f"{len(runtimes_to_analyze)}_runtimes"
                        st.download_button(
                            label="Export to CSV",
                            data=csv,
                            file_name=f"error_logs_{runtime_label}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                            mime="text/csv"
                        )
                    with col2:
                        if st.button("Refresh Data"):
                            st.cache_data.clear()
                            st.rerun()
                    with col3:
                        st.markdown(
                            f"<div style='text-align: right; padding-top: 8px; font-size: 0.9em; color: #475569;'>"
                            f"<b>Total:</b> {total_logs} | <b>Errors:</b> {error_count} | <b>Warnings:</b> {warning_count} | <b>Processors:</b> {unique_processors}"
                            f"</div>",
                            unsafe_allow_html=True
                        )
                    
                    # AG Grid table with advanced features
                    grid_response = create_aggrid_table(error_log_df, height=1500)
                    
                    # Show selection info
                    selected_rows = grid_response.get('selected_rows', [])
                    if selected_rows is not None and len(selected_rows) > 0:
                        st.info(f"✅ {len(selected_rows)} row(s) selected")
                        if st.button("📋 Copy Selected Messages"):
                            messages = "\n\n---\n\n".join([row['MESSAGE'] for row in selected_rows])
                            st.code(messages, language=None)
                
                with tab2:
                    st.caption("Errors are automatically grouped by similarity to identify recurring issues")
                    
                    grouped_df = group_similar_errors(error_log_df)
                    
                    if not grouped_df.empty:
                        # Show grouped patterns
                        for idx, row in grouped_df.head(10).iterrows():
                            with st.expander(
                                f"**{row['OCCURRENCES']} occurrences** | First: {row['FIRST_SEEN']} | Last: {row['LAST_SEEN']}",
                                expanded=(idx == 0)
                            ):
                                st.markdown(f"**Affected Processors:** {row['PROCESSORS']}")
                                st.markdown("**Sample Error Message:**")
                                st.code(row['SAMPLE_MESSAGE'][:500], language=None)
                                
                                # Show individual occurrences
                                if st.button(f"Show all {row['OCCURRENCES']} occurrences", key=f"show_{idx}"):
                                    matching_logs = error_log_df[
                                        error_log_df['MESSAGE'].apply(normalize_error_message) == row['NORMALIZED_MSG']
                                    ].sort_values('TIMESTAMP', ascending=False)
                                    st.dataframe(matching_logs[['TIMESTAMP', 'PROCESSOR', 'MESSAGE']], use_container_width=True)
                    else:
                        st.info("No patterns found. Try adjusting your filters.")
            else:
                st.success("✅ No logs found matching your filters!")
    else:
        st.success("✅ No errors found for the selected filters!")
