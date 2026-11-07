import os
import sqlite3

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# --- 1. SAYFA VE VERİ AYARLARI ---
st.set_page_config(layout="wide", page_title="Lojistik Komuta Merkezi")

@st.cache_resource
def get_db_connection():
    # check_same_thread=False ile Streamlit'in farklı thread'lerden bağlanmasına izin veriyoruz
    return sqlite3.connect('lojistik_merkez.db', check_same_thread=False)

@st.cache_data
def load_graph_structure():
    import json
    with open('data/nodes.json', 'r', encoding='utf-8') as f:
        nodes = json.load(f)
    with open('data/edges.json', 'r', encoding='utf-8') as f:
        edges = json.load(f)
    return nodes, edges

conn = get_db_connection()

# Veritabanı var mı kontrolü
try:
    toplam_gun = pd.read_sql("SELECT MAX(gun) as max_gun FROM logs", conn).iloc[0]['max_gun']
    if pd.isna(toplam_gun): raise ValueError
except:
    st.error("SİSTEM HATASI: 'lojistik_merkez.db' bulunamadı veya boş. Lütfen önce engine.py dosyasını çalıştırıp veritabanını oluşturun.")
    st.stop()

# --- 2. İSKELET VE ZAMAN MAKİNESİ ---
st.title("Lojistik Komuta Merkezi: Gölge İkiz Testi")


def format_tr(sayi):
    digits = f"{float(sayi):,.0f}"
    return digits.replace(',', '.')


def format_decimal(sayi, decimals=2):
    """Format a possibly fractional number with Turkish separators."""
    raw = f"{float(sayi):,.{decimals}f}"
    if "." in raw:
        raw = raw.rstrip("0").rstrip(".")
    # Swap separators so thousands use "." and the decimal part uses ",".
    return raw.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


# Benchmark artefacts (written by experiments.py).  Results are always read
# from the files; no experiment number is hard-coded in this dashboard.
# FINAL_RESULTS_DIR: interleaved allocation + in-transit shocks (final model).
FINAL_RESULTS_DIR = "results_in_transit"
# INTERLEAVED_DIR: interleaved allocation with shocks known in advance.
INTERLEAVED_DIR = "results_interleaved"
# SEQUENTIAL_DIR: old sequential allocation variant.
SEQUENTIAL_DIR = "results"

# Sensitivity artefacts (written by sensitivity.py).
SENSITIVITY_DIR = "results_sensitivity"

SENSITIVITY_SCENARIO_ORDER = (
    "base",
    "shocks_x0.5",
    "shocks_x1.5",
    "shocks_x2",
    "duration_x0.5",
    "duration_x1.5",
    "demand_x0.8",
    "demand_x1.2",
    "mobilization_1.25",
    "growth_1.01",
)

SENSITIVITY_SCENARIO_LABELS = {
    "base": "Temel senaryo",
    "shocks_x0.5": "Şok sıklığı ×0,5",
    "shocks_x1.5": "Şok sıklığı ×1,5",
    "shocks_x2": "Şok sıklığı ×2",
    "duration_x0.5": "Şok süresi ×0,5",
    "duration_x1.5": "Şok süresi ×1,5",
    "demand_x0.8": "Talep ×0,8",
    "demand_x1.2": "Talep ×1,2",
    "mobilization_1.25": "Seferberlik ×1,25",
    "growth_1.01": "Büyüme %1",
}

# (reference config, candidate config, Turkish column label)
SENSITIVITY_PAIRS = (
    ("BASELINE", "CAPACITY_ONLY", "Esnek kapasite etkisi"),
    ("CAPACITY_ONLY", "ROUTING_CAPACITY", "Yönlendirme katkısı"),
    ("ROUTING_CAPACITY", "FULL", "Öğrenme katkısı"),
    ("ROUTING", "ROUTING_LEARNING", "Öğrenme (kapasitesiz)"),
)

CONFIG_LABELS = {
    "BASELINE": "Temel ağ",
    "ROUTING": "Akıllı yönlendirme",
    "ROUTING_LEARNING": "Yönlendirme + öğrenme",
    "CAPACITY_ONLY": "Esnek kapasite",
    "ROUTING_CAPACITY": "Yönlendirme + kapasite",
    "FULL": "Tam antikırılgan",
}


def config_label(name):
    """Return the Turkish display label, or the raw name when unknown."""
    return CONFIG_LABELS.get(name, name)


def load_mean_backlog(directory, config="BASELINE"):
    """Read a config's mean backlog from summary.csv, falling back to runs.csv."""
    summary_file = os.path.join(directory, "summary.csv")
    if os.path.isfile(summary_file):
        frame = pd.read_csv(summary_file)
        if {"config", "mean_backlog_ton_days"}.issubset(frame.columns):
            selected = frame[frame["config"] == config]
            if not selected.empty:
                return float(selected.iloc[0]["mean_backlog_ton_days"])
    runs_file = os.path.join(directory, "runs.csv")
    if os.path.isfile(runs_file):
        frame = pd.read_csv(runs_file)
        if {"config", "backlog_ton_days"}.issubset(frame.columns):
            selected = frame[frame["config"] == config]
            if not selected.empty:
                return float(selected["backlog_ton_days"].mean())
    return None


def paired_row(paired_df, reference, config):
    """Return the paired-comparison row as a dict, or None when absent."""
    if not {"reference", "config"}.issubset(paired_df.columns):
        return None
    selected = paired_df[
        (paired_df["reference"] == reference) & (paired_df["config"] == config)
    ]
    if selected.empty:
        return None
    return selected.iloc[0].to_dict()


def paired_sentence(row, candidate_label, reference_label, comparison_note=""):
    """Describe a paired comparison using only numbers from the CSV row."""
    reduction = float(row["mean_relative_reduction_pct"])
    low = float(row["ci95_low"])
    high = float(row["ci95_high"])
    wins = int(row["wins"])
    n = int(row["n"])
    if reduction >= 0:
        direction = f"ortalama %{reduction:.2f} daha az birikim üretti"
    else:
        direction = f"ortalama %{abs(reduction):.2f} daha fazla birikim üretti"
    return (
        f"- **{candidate_label}** (referans: {reference_label}) {direction} "
        f"(GA %{low:.2f} .. %{high:.2f}; {wins}/{n} tohumda daha iyi)."
        f"{comparison_note}"
    )


def build_component_chart(summary_df):
    """Bar chart of mean backlog with the CSV's 95% CI as asymmetric error bars."""
    chart_df = summary_df.dropna(subset=["mean_backlog_ton_days"]).copy()
    chart_df["display_label"] = chart_df["config"].map(config_label)
    figure = go.Figure(
        go.Bar(
            x=chart_df["display_label"],
            y=chart_df["mean_backlog_ton_days"],
            name="Ortalama birikim",
            marker_color="#00bfff",
            error_y=dict(
                type="data",
                symmetric=False,
                array=(
                    chart_df["ci95_high_backlog_ton_days"]
                    - chart_df["mean_backlog_ton_days"]
                ).clip(lower=0).tolist(),
                arrayminus=(
                    chart_df["mean_backlog_ton_days"]
                    - chart_df["ci95_low_backlog_ton_days"]
                ).clip(lower=0).tolist(),
            ),
        )
    )
    figure.update_layout(
        title="Yapılandırma başına ortalama birikim (95% GA)",
        xaxis_title="Yapılandırma",
        yaxis_title="Ortalama birikim (ton×gün)",
        height=450,
        margin=dict(t=60, b=60, l=60, r=20),
        showlegend=False,
    )
    return figure, chart_df


def build_paired_table(paired_df):
    """Display frame for paired.csv; unknown config names stay as they are."""
    def format_wins(row):
        return f"{int(row['wins'])}/{int(row['n'])}"

    return pd.DataFrame({
        "Referans": paired_df["reference"].map(config_label),
        "Yapılandırma": paired_df["config"].map(config_label),
        "Ortalama azalma (%)": paired_df[
            "mean_relative_reduction_pct"
        ].map(lambda value: f"{value:+.2f}"),
        "GA %95": paired_df["ci95_low"].map(lambda value: f"{value:+.2f}"),
        "GB %95": paired_df["ci95_high"].map(lambda value: f"{value:+.2f}"),
        "Kazanç (tohum)": paired_df.apply(format_wins, axis=1),
    })


def build_conclusion_lines(chart_df, paired_df):
    """Generate the conclusions strictly from the summary/paired CSV numbers."""
    lines = []
    best_row = chart_df.loc[chart_df["mean_backlog_ton_days"].idxmin()]
    lines.append(
        f"- En düşük ortalama birikim **{config_label(best_row['config'])}** "
        f"yapılandırmasında: {format_tr(best_row['mean_backlog_ton_days'])} "
        f"ton×gün (95% GA "
        f"{format_tr(best_row['ci95_low_backlog_ton_days'])} .. "
        f"{format_tr(best_row['ci95_high_backlog_ton_days'])} ton×gün)."
    )
    for candidate in ("CAPACITY_ONLY", "FULL"):
        row = paired_row(paired_df, "BASELINE", candidate)
        if row is not None:
            lines.append(
                paired_sentence(row, config_label(candidate), config_label("BASELINE"))
            )
    row = paired_row(paired_df, "CAPACITY_ONLY", "FULL")
    if row is not None:
        lines.append(
            paired_sentence(
                row,
                config_label("FULL"),
                config_label("CAPACITY_ONLY"),
            )
        )
    # What risk learning adds on top of routing + capacity.
    row = paired_row(paired_df, "ROUTING_CAPACITY", "FULL")
    if row is not None:
        sentence = paired_sentence(
            row, config_label("FULL"), config_label("ROUTING_CAPACITY")
        )
        lines.append(
            "- **Risk öğrenmesinin katkısı:** " + sentence.removeprefix("- ")
        )

    # The sequential run predates the allocation column, so only compare it
    # when both benchmark directories are actually present.
    sequential_summary = os.path.join(SEQUENTIAL_DIR, "summary.csv")
    interleaved_summary = os.path.join(INTERLEAVED_DIR, "summary.csv")
    if os.path.isfile(sequential_summary) and os.path.isfile(interleaved_summary):
        sequential_baseline = load_mean_backlog(SEQUENTIAL_DIR)
        interleaved_baseline = load_mean_backlog(INTERLEAVED_DIR)
        if (
            sequential_baseline is not None
            and sequential_baseline > 0
            and interleaved_baseline is not None
        ):
            difference_pct = (
                (sequential_baseline - interleaved_baseline)
                / sequential_baseline
                * 100
            )
            lines.append(
                f"- **Adil tahsisin etkisi:** Temel ağ ortalama birikimi sıralı "
                f"tahsiste {format_tr(sequential_baseline)} ton×gün, iç içe "
                f"tahsiste {format_tr(interleaved_baseline)} ton×gün "
                f"(iç içe tahsis %{difference_pct:.2f} daha az)."
            )
    return lines


# --- BİLEŞEN ANALİZİ (ADİL TAHSİS) ---
st.markdown("### Bileşen Analizi (50 tohum × 20 yıl)")

final_summary_path = os.path.join(FINAL_RESULTS_DIR, "summary.csv")
final_paired_path = os.path.join(FINAL_RESULTS_DIR, "paired.csv")

if not (
    os.path.isfile(final_summary_path)
    and os.path.isfile(final_paired_path)
):
    st.info(
        "Bileşen analizi sonuçları bulunamadı. Bu bölümü görmek için proje "
        "kökünde şu komutu çalıştırın: "
        "`python experiments.py --seeds 50 --allocation interleaved "
        "--shock-timing in_transit --out results_in_transit`"
    )
else:
    try:
        summary_df = pd.read_csv(final_summary_path)
        paired_df = pd.read_csv(final_paired_path)
    except (OSError, pd.errors.ParserError, pd.errors.EmptyDataError) as error:
        st.warning(f"Bileşen analizi dosyaları okunamadı: {error}")
        summary_df = pd.DataFrame()
        paired_df = pd.DataFrame()

    required_summary = {
        "config",
        "mean_backlog_ton_days",
        "ci95_low_backlog_ton_days",
        "ci95_high_backlog_ton_days",
    }
    required_paired = {
        "reference",
        "config",
        "mean_relative_reduction_pct",
        "ci95_low",
        "ci95_high",
        "wins",
        "n",
    }
    summary_ok = not summary_df.empty and required_summary.issubset(
        summary_df.columns
    )
    paired_ok = not paired_df.empty and required_paired.issubset(
        paired_df.columns
    )

    if not summary_ok:
        st.warning(
            "results_in_transit/summary.csv beklenen sütunları içermiyor; "
            "bileşen analizi gösterilemiyor."
        )
    else:
        chart_figure, chart_df = build_component_chart(summary_df)
        if chart_df.empty:
            st.warning(
                "results_in_transit/summary.csv içinde geçerli bir ortalama "
                "birikim satırı yok; bileşen analizi gösterilemiyor."
            )
        else:
            st.plotly_chart(chart_figure, width="stretch")

            if not paired_ok:
                st.warning(
                    "results_in_transit/paired.csv beklenen sütunları "
                    "içermiyor; eşleştirilmiş karşılaştırmalar gösterilemiyor."
                )
            else:
                st.markdown(
                    "**Eşleştirilmiş karşılaştırmalar** (pozitif azalma, "
                    "yapılandırmanın referanstan daha az birikim ürettiği "
                    "anlamına gelir)"
                )
                st.dataframe(
                    build_paired_table(paired_df),
                    width="stretch",
                    hide_index=True,
                )
                st.markdown(
                    "\n".join(build_conclusion_lines(chart_df, paired_df))
                )

# --- DUYARLILIK ANALİZİ (TEK PARAMETRE DEĞİŞİMİ) ---
st.markdown("---")
st.markdown("### Duyarlılık Analizi (tek parametre değişimi, 20 tohum)")


def sensitivity_cell(row):
    """Format one paired comparison as '+x.x [a, b]' with one decimal."""
    if row is None:
        return "—"
    mean = row["mean_relative_reduction_pct"]
    low = row["ci95_low"]
    high = row["ci95_high"]
    if pd.isna(mean) or pd.isna(low) or pd.isna(high):
        return "—"
    return f"%{float(mean):+.1f} [{float(low):.1f}, {float(high):.1f}]"


def sensitivity_table(paired_df):
    """Rows = scenario (Turkish labels), columns = the four configured pairs."""
    present = list(paired_df["scenario"].dropna().unique())
    ordered = [
        scenario for scenario in SENSITIVITY_SCENARIO_ORDER if scenario in present
    ]
    unknown = [scenario for scenario in present if scenario not in ordered]
    rows = []
    scenario_labels = []
    for scenario in ordered + unknown:
        scenario_rows = paired_df[paired_df["scenario"] == scenario]
        display = {}
        for reference, candidate, column_label in SENSITIVITY_PAIRS:
            display[column_label] = sensitivity_cell(
                paired_row(scenario_rows, reference, candidate)
            )
        rows.append(display)
        scenario_labels.append(SENSITIVITY_SCENARIO_LABELS.get(scenario, scenario))
    table = pd.DataFrame(rows, columns=[label for _, _, label in SENSITIVITY_PAIRS])
    table.insert(0, "Senaryo", scenario_labels)
    return table


def pair_ci_above_zero(paired_df, reference, candidate):
    """Count scenarios where this pair's CI lies entirely above zero."""
    selected = paired_df[
        (paired_df["reference"] == reference) & (paired_df["config"] == candidate)
    ]
    if selected.empty:
        return 0, 0
    return int((selected["ci95_low"] > 0).sum()), len(selected)


sensitivity_paired_path = os.path.join(SENSITIVITY_DIR, "paired.csv")
REQUIRED_SENSITIVITY = {
    "scenario",
    "reference",
    "config",
    "mean_relative_reduction_pct",
    "ci95_low",
    "ci95_high",
    "wins",
    "n",
}

if not os.path.isfile(sensitivity_paired_path):
    st.info(
        "Duyarlılık analizi sonuçları bulunamadı. Bu bölümü görmek için "
        "proje kökünde şu komutu çalıştırın: "
        "`python sensitivity.py --seeds 20 --out results_sensitivity`"
    )
else:
    try:
        sensitivity_df = pd.read_csv(sensitivity_paired_path)
    except (OSError, pd.errors.ParserError, pd.errors.EmptyDataError) as error:
        st.warning(f"Duyarlılık analizi dosyası okunamadı: {error}")
        sensitivity_df = pd.DataFrame()

    if sensitivity_df.empty or not REQUIRED_SENSITIVITY.issubset(
        sensitivity_df.columns
    ):
        st.warning(
            "results_sensitivity/paired.csv beklenen sütunları içermiyor; "
            "duyarlılık analizi gösterilemiyor."
        )
    else:
        st.markdown(
            "**Senaryo bazında eşleştirilmiş etkiler** (hücre biçimi: "
            "ortalama % değişim [%95 GA alt, üst]; pozitif değer aday "
            "yapılandırmanın referanstan daha az birikim ürettiğini gösterir)"
        )
        st.dataframe(
            sensitivity_table(sensitivity_df),
            width="stretch",
            hide_index=True,
        )

        capacity_above, capacity_total = pair_ci_above_zero(
            sensitivity_df, "BASELINE", "CAPACITY_ONLY"
        )
        learning_above, learning_total = pair_ci_above_zero(
            sensitivity_df, "ROUTING_CAPACITY", "FULL"
        )
        st.markdown(
            f"- Esnek kapasite etkisinin GA'sı {capacity_total} senaryonun "
            f"{capacity_above} tanesinde tamamen 0'ın üzerinde; öğrenme "
            f"katkısının GA'sı {learning_total} senaryonun {learning_above} "
            f"tanesinde tamamen 0'ın üzerinde."
        )

st.markdown("---")

# --- YAN PANEL: JÜRİ RAPORU (SQL AGGREGATION) ---
totals = pd.read_sql("SELECT SUM(f_kuyruk) as f_top, SUM(a_kuyruk) as a_top FROM logs", conn).iloc[0]
kuyruk_f_toplam = totals['f_top']
kuyruk_a_toplam = totals['a_top']
af_skoru = ((kuyruk_f_toplam - kuyruk_a_toplam) / kuyruk_f_toplam * 100) if kuyruk_f_toplam > 0 else 0

st.sidebar.title("JÜRİ SONUÇ KARNESİ")
st.sidebar.markdown("---")
st.sidebar.markdown("### 1. Kıyaslama Skoru (A/B Testi)")
st.sidebar.metric(
    "Geleneksel Ağ (Toplam Birikim)",
    f"{format_tr(kuyruk_f_toplam)} ton×gün",
    help="Günlük birikimlerin tüm günler boyunca toplamı; birim ton×gün.",
)
st.sidebar.metric(
    "Antikırılgan Ağ (Toplam Birikim)",
    f"{format_tr(kuyruk_a_toplam)} ton×gün",
    help="Günlük birikimlerin tüm günler boyunca toplamı; birim ton×gün.",
)
st.sidebar.metric(
    "AĞLAR ARASI KAZANÇ (Avantaj)",
    f"%{af_skoru:.2f}",
    delta=f"{format_tr(kuyruk_f_toplam - kuyruk_a_toplam)} ton×gün Avantaj",
    delta_color="normal",
)
st.sidebar.markdown("---")

# --- MALİYET VARSAYIMLARI (EDITABLE) ---
st.sidebar.markdown("### Maliyet varsayımları")
penalty_cost_per_ton_day = st.sidebar.number_input(
    "Ceza ($ / ton×gün)",
    min_value=0.0,
    value=120.0,
    step=10.0,
    help="Birikimde bekleyen her ton×gün için ödenen ceza.",
)
capacity_build_cost_per_ton = st.sidebar.number_input(
    "Kapasite inşa maliyeti ($ / kalıcı ton)",
    min_value=0.0,
    value=4500.0,
    step=100.0,
    help="Kalıcı kapasitenin her tonu için bir kerelik CapEx.",
)
mobilization_cost_per_ton = st.sidebar.number_input(
    "Seferberlik maliyeti ($ / ek günlük ton)",
    min_value=0.0,
    value=15.0,
    step=1.0,
    help=(
        "Seferberlik günü başına ek kapasitenin tonu başına maliyet. "
        "Üst sınır: ek kapasite = 0.5 × 1.15 × o günün a_kapasite değeri."
    ),
)

nodes_meta, edges_meta = load_graph_structure()


def finansal_analiz_yap(f_toplam, a_toplam, db_conn, penalty_cost,
                        build_cost, mobilization_cost):
    saved_ton_days = f_toplam - a_toplam
    brut_tasarruf = saved_ton_days * penalty_cost

    df_kapasite = pd.read_sql("SELECT a_kapasite FROM logs", db_conn)

    if not df_kapasite.empty and 'a_kapasite' in df_kapasite.columns:
        # Measure growth against the nominal capacity in data/edges.json; the
        # first logged day may already include growth.
        baslangic_kap = sum(e['kapasite_ton'] for e in edges_meta)
        max_kap = df_kapasite['a_kapasite'].max()
        toplam_yatirim = (max_kap - baslangic_kap) * build_cost
    else:
        toplam_yatirim = 0

    # Older databases were written before the a_seferberlik column existed;
    # they simply have no mobilization record, so the cost defaults to zero.
    columns = [
        row[1] for row in db_conn.execute("PRAGMA table_info(logs)").fetchall()
    ]
    if 'a_seferberlik' in columns:
        df_seferberlik = pd.read_sql(
            "SELECT a_kapasite FROM logs WHERE a_seferberlik = 1", db_conn
        )
        # Upper bound: 0.5 * 1.15 * total capacity on every mobilized day.
        mobilization_extra_tons = (
            0.5 * 1.15 * df_seferberlik['a_kapasite']
        ).sum()
        mobilization_cost_total = (
            float(mobilization_extra_tons) * mobilization_cost
        )
        has_mobilization_data = True
    else:
        mobilization_cost_total = 0.0
        has_mobilization_data = False

    total_cost = toplam_yatirim + mobilization_cost_total
    net_kazanc = brut_tasarruf - total_cost
    roi = (net_kazanc / total_cost * 100) if total_cost > 0 else 0.0
    return (
        brut_tasarruf,
        toplam_yatirim,
        mobilization_cost_total,
        net_kazanc,
        roi,
        has_mobilization_data,
    )


(
    brut,
    yatirim,
    mobilization_cost_total,
    net,
    roi_yuzdesi,
    has_mobilization_data,
) = finansal_analiz_yap(
    kuyruk_f_toplam,
    kuyruk_a_toplam,
    conn,
    penalty_cost_per_ton_day,
    capacity_build_cost_per_ton,
    mobilization_cost_per_ton,
)

if not has_mobilization_data:
    st.warning(
        "Veritabanında 'a_seferberlik' sütunu yok (eski veritabanı). "
        "Seferberlik maliyeti 0 varsayıldı; güncel sonuçlar için "
        "engine.py ile veritabanını yeniden oluşturun."
    )

st.markdown("### 20 Yıllık Stratejik ROI Raporu")
st.caption(
    "Varsayımlar: ceza {ceza} $/ton×gün, kapasite inşası {insaat} $/kalıcı ton, "
    "seferberlik {seferberlik} $/ek günlük ton. Toplam maliyet = CapEx + "
    "seferberlik maliyeti.".format(
        ceza=format_decimal(penalty_cost_per_ton_day),
        insaat=format_decimal(capacity_build_cost_per_ton),
        seferberlik=format_decimal(mobilization_cost_per_ton),
    )
)
f1, f2, f3 = st.columns(3)

f1.metric(
    "Brüt Tasarruf",
    f"${format_tr(brut)}",
    help="Kurtarılan ton×gün başına ceza bedeli.",
)
f2.metric(
    "Altyapı Yatırım (CapEx)",
    f"${format_tr(yatirim)}",
    help="Kalıcı kapasite artışının maliyeti.",
)
f3.metric(
    "Seferberlik Maliyeti",
    f"${format_tr(mobilization_cost_total)}",
    help="Seferberlik günlerindeki ek kapasitenin üst sınır maliyeti.",
)
f4, f5 = st.columns(2)
f4.metric(
    "NET EKONOMİK KAZANÇ",
    f"${format_tr(net)}",
    help="Brüt tasarruf eksi toplam maliyet (CapEx + seferberlik).",
)
f5.metric(
    "ROI",
    f"%{roi_yuzdesi:.2f}",
    help="Net kazanç / toplam maliyet.",
)
st.markdown("---")

# Ana Kontrolcü: Zaman Kaydırıcısı
secilen_gun = int(st.slider("Zaman Çizelgesi (Gün)", min_value=1, max_value=int(toplam_gun), value=1))

# --- 3. KARDİYOVASKÜLER EKRANLAR (CANLI METRİKLER) ---
st.subheader(f"Simülasyon Günü: {secilen_gun}")

gunluk_log = pd.read_sql("SELECT * FROM logs WHERE gun = ?", conn, params=(secilen_gun,)).iloc[0]
# A shock with start gun g and duration sure is active while g <= d < g + sure.
aktif_soklar = pd.read_sql(
    "SELECT * FROM events WHERE gun <= ? AND (gun + sure) > ?",
    conn,
    params=(secilen_gun, secilen_gun),
)
evrim_verisi = pd.read_sql("SELECT * FROM evrim WHERE gun = ?", conn, params=(secilen_gun,))

# Aktif Şok Uyarı Sistemi
if not aktif_soklar.empty:
    for _, sok in aktif_soklar.iterrows():
        kalan_sure = (sok['gun'] + sok['sure']) - secilen_gun
        st.error(f"AKTİF ŞOK: {sok['id']} | Etki Alanı: {sok['lokasyon']} | Kalan Süre: {kalan_sure} Gün")
else:
    st.success("Sistem Normal: Aktif meteorolojik veya sismik şok yok.")

st.markdown("### Ağ Durumu Karşılaştırması")
col1, col2 = st.columns(2)

with col1:
    st.info("Kırılgan Ağ (Geleneksel - Öğrenmeyen)")
    k_kuyruk = gunluk_log["f_kuyruk"]
    k_stres = gunluk_log["f_stres"]
    st.metric("Bekleyen Yük (Kuyruk)", f"{k_kuyruk:,.0f} Ton")
    st.progress(min(max(k_stres, 0.0), 1.0), text=f"Sistem Stresi: %{k_stres*100:.1f}")

with col2:
    st.success("Antikırılgan Ağ (Tam: yönlendirme + öğrenme + kapasite)")
    a_kuyruk = gunluk_log["a_kuyruk"]
    a_stres = gunluk_log["a_stres"]
    st.metric(
        "Bekleyen Yük (Kuyruk)",
        f"{a_kuyruk:,.0f} Ton",
        delta=f"{k_kuyruk - a_kuyruk:,.0f} Ton Kurtarıldı",
        delta_color="normal",
    )
    st.progress(min(max(a_stres, 0.0), 1.0), text=f"Sistem Stresi: %{a_stres*100:.1f}")

# Evrim Raporu
evrim_dict = {}
if not evrim_verisi.empty:
    evrim_dict = {row['edge_id']: row['kapasite'] for _, row in evrim_verisi.iterrows()}
    st.markdown("### Lojistik Hipertrofi (Evrim Raporu)")
    büyüyen_hatlar = ", ".join([f"{k}: {v} Ton" for k, v in evrim_dict.items()])
    st.warning(f"Kapasitesi Artırılan Alternatif Damarlar: {büyüyen_hatlar}")


# --- 4. CANLI TOPOLOJİ (AĞ HARİTASI) ---
st.markdown("---")
st.subheader("Canlı Ağ Topolojisi ve Evrim Haritası")
st.markdown("**Kırmızı Düğümler**: Deprem Vurmuş | **Kesik Kırmızı Çizgiler**: Kapanan / Yarı Kapasite Çalışan Yollar | **Yeşil Kalın Çizgiler**: Büyüyen alternatif yollar")

nodes_meta, edges_meta = load_graph_structure()
sehir_kordinatlari = {
    "Mersin": (0, 0), "Adana": (1.5, 0.5), "İskenderun": (2.5, -1.0),
    "Gaziantep": (4.0, 0.5), "Kahramanmaraş": (3.0, 2.0),
    "Kayseri": (2.0, 4.5), "Konya": (0.0, 3.5)
}

sok_hedef_dugumler = set()
sok_hedef_kenarlar = set()

for _, sok in aktif_soklar.iterrows():
    hedef = sok['lokasyon']
    sok_hedef_dugumler.add(hedef)
    for e in edges_meta:
        if e['kaynak'] == hedef or e['hedef'] == hedef:
            sok_hedef_kenarlar.add(e['id'])

grafik_verileri = []

for e in edges_meta:
    kaynak = e["kaynak"]
    hedef = e["hedef"]
    e_id = e["id"]
    
    x0, y0 = sehir_kordinatlari[kaynak]
    x1, y1 = sehir_kordinatlari[hedef]
    
    renk = "rgba(180, 180, 180, 0.3)"
    kalinlik = 2
    cizgi_stili = "solid"
    hover_metni = f"{e_id} - {kaynak} -> {hedef} | {e['mod']}<br>Kapasite: {e['kapasite_ton']} Ton"
    
    if e_id in evrim_dict:
        yeni_kapasite = evrim_dict[e_id]
        if yeni_kapasite > e["kapasite_ton"]:
            renk = "#00ff88"
            buyume_orani = (yeni_kapasite / e["kapasite_ton"])
            kalinlik = min(8, 2 + (buyume_orani * 2))
            hover_metni = f"EVRİM: {e_id} | {kaynak}->{hedef}<br>Eski: {e['kapasite_ton']} -> YENİ: {yeni_kapasite} Ton"
            
    if e_id in sok_hedef_kenarlar:
        renk = "#ff3333"
        kalinlik = 4
        cizgi_stili = "dashdot"
        hover_metni = f"ŞOK ALTINDA: {e_id}<br>Hat çalışamıyor veya felç oldu!"
        
    grafik_verileri.append(
        go.Scatter(x=[x0, x1, None], y=[y0, y1, None], mode='lines',
                   line=dict(width=kalinlik, color=renk, dash=cizgi_stili),
                   hoverinfo='text', text=[hover_metni]*3, showlegend=False)
    )

node_x, node_y, node_colors, node_sizes, node_texts = [], [], [], [], []

for n in nodes_meta:
    x_pos, y_pos = sehir_kordinatlari.get(n["id"], (0,0))
    node_x.append(x_pos)
    node_y.append(y_pos)
    
    if n["id"] in sok_hedef_dugumler:
        node_colors.append("#ff0000") 
        node_sizes.append(40)
        node_texts.append(f"{n['id']}")
    else:
        node_colors.append("#00bfff") 
        node_sizes.append(25)
        node_texts.append(n["id"])

grafik_verileri.append(
    go.Scatter(x=node_x, y=node_y, mode='markers+text', text=node_texts, textposition="bottom center",
               hoverinfo='text', textfont=dict(color="white", size=14, family="Arial Black"),
               marker=dict(showscale=False, color=node_colors, size=node_sizes, line=dict(color='rgba(255,255,255,0.7)', width=2)))
)

fig_map = go.Figure(data=grafik_verileri)
fig_map.update_layout(plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)",
                      xaxis=dict(showgrid=False, zeroline=False, showticklabels=False),
                      yaxis=dict(showgrid=False, zeroline=False, showticklabels=False),
                      height=600, margin=dict(t=10, b=10, l=10, r=10), hovermode='closest')

st.plotly_chart(fig_map, width="stretch")

# --- 5. COĞRAFİ FELAKET KRONOLOJİSİ VE HABER BÜLTENİ ---
st.markdown("---")
st.subheader("Kriz Bülteni ve Şehir Risk Analizi")

if not aktif_soklar.empty:
    for _, sok in aktif_soklar.iterrows():
        tip = sok.get('tip', 'BİLİNMEYEN')
        sehir = sok.get('lokasyon', 'Bilinmeyen Lokasyon')
        sure = sok.get('sure', 0)
        
        if tip == "KAR": st.info(f"**Kış Şoku:** {sehir} bölgesinde ağır kar fırtınası ve buzlanma. Kapanma süresi: {sure} gün.")
        elif tip == "SEL": st.warning(f"**Taşkın:** {sehir} sular altında. Yollar kapalı. İyileşme süresi: {sure} gün.")
        elif tip == "YANGIN": st.error(f"**Aşırı Isı/Yangın:** {sehir} kırsalında yangın. Lojistik hatlar daraldı. Süre: {sure} gün.")
        elif "DEPREM" in tip: st.error(f"**SİSMİK YIKIM ({tip}):** {sehir} merkezli deprem. Altyapı ağır hasarlı. Onarım süresi: {sure} gün.")
else:
    st.success("Tüm şehirlerde meteorolojik ve sismik şartlar lojistik operasyonlar için uygun.")

yil = ((secilen_gun - 1) // 365) + 1
st.markdown(f"**Yıl {yil} - Kümülatif Kriz Raporu:**")

yil_baslangic = (yil - 1) * 365
yil_bitis = yil * 365

yillik_soklar = pd.read_sql("SELECT tip, COUNT(*) as adet FROM events WHERE gun > ? AND gun <= ? GROUP BY tip", conn, params=(yil_baslangic, yil_bitis))
sok_dict = {row['tip']: row['adet'] for _, row in yillik_soklar.iterrows()}

col_k, col_s, col_y, col_d = st.columns(4)
col_k.metric("Kar Fırtınası", f"{sok_dict.get('KAR', 0)} Kez")
col_s.metric("Sel / Taşkın", f"{sok_dict.get('SEL', 0)} Kez")
col_y.metric("Yangın", f"{sok_dict.get('YANGIN', 0)} Kez")
toplam_deprem = sok_dict.get('DEPREM-MINOR', 0) + sok_dict.get('DEPREM-MAJOR', 0)
col_d.metric("Deprem", f"{toplam_deprem} Kez")

# --- 6. ZAMAN SERİSİ GRAFİKLERİ (20 YILLIK EKG) ---
st.markdown("---")
st.subheader("20 Yıllık Performans Grafikleri (Bütünsel Bakış)")

downsampled_df = pd.read_sql('''
    SELECT 
        (gun / 7) * 7 as gun, 
        AVG(f_kuyruk) as "Geleneksel Ağ (Ton)", 
        AVG(a_kuyruk) as "Antikırılgan Ağ (Ton)",
        AVG(f_stres) as "Geleneksel Stres", 
        AVG(a_stres) as "Antikırılgan Stres"
    FROM logs
    GROUP BY (gun / 7)
    ORDER BY gun
''', conn).set_index("gun")

grafik_kolon1, grafik_kolon2 = st.columns(2)

with grafik_kolon1:
    st.markdown("**Şok Sönümleme Hızı (7 Günlük Ortalamalar)**")
    st.line_chart(downsampled_df[["Geleneksel Ağ (Ton)", "Antikırılgan Ağ (Ton)"]], color=["#ff4b4b", "#00cc66"])

with grafik_kolon2:
    st.markdown("**Sistem Stres İndeksi (0.0 - 1.0) - Tansiyon Haritası**")
    st.line_chart(downsampled_df[["Geleneksel Stres", "Antikırılgan Stres"]], color=["#ff4b4b", "#00cc66"])
