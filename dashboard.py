import streamlit as st
import sqlite3
import pandas as pd
import plotly.graph_objects as go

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
st.markdown("---")

# --- YAN PANEL: JÜRİ RAPORU (SQL AGGREGATION) ---
totals = pd.read_sql("SELECT SUM(f_kuyruk) as f_top, SUM(a_kuyruk) as a_top FROM logs", conn).iloc[0]
kuyruk_f_toplam = totals['f_top']
kuyruk_a_toplam = totals['a_top']
af_skoru = ((kuyruk_f_toplam - kuyruk_a_toplam) / kuyruk_f_toplam * 100) if kuyruk_f_toplam > 0 else 0

yari_totals = pd.read_sql('''
    SELECT 
        SUM(CASE WHEN gun <= 3650 THEN a_kuyruk ELSE 0 END) as ilk_yari,
        SUM(CASE WHEN gun > 3650 THEN a_kuyruk ELSE 0 END) as ikinci_yari
    FROM logs
''', conn).iloc[0]
ilk_yari_a = yari_totals['ilk_yari']
ikinci_yari_a = yari_totals['ikinci_yari']
ogrenme_skoru = ((ilk_yari_a - ikinci_yari_a) / ilk_yari_a * 100) if ilk_yari_a > 0 else 0

st.sidebar.title("JÜRİ SONUÇ KARNESİ")
st.sidebar.markdown("---")
st.sidebar.markdown("### 1. Kıyaslama Skoru (A/B Testi)")
st.sidebar.metric("Geleneksel Ağ (Toplam Hasar)", f"{kuyruk_f_toplam:,.0f} Ton")
st.sidebar.metric("Antikırılgan Ağ (Toplam Hasar)", f"{kuyruk_a_toplam:,.0f} Ton")
st.sidebar.metric("AĞLAR ARASI KAZANÇ (Avantaj)", f"%{af_skoru:.2f}", delta=f"{kuyruk_f_toplam - kuyruk_a_toplam:,.0f} Ton Avantaj", delta_color="normal")

st.sidebar.markdown("---")
st.sidebar.markdown("### 2. Evrimsel Öğrenme Skoru")
st.sidebar.markdown("*(Antikırılgan ağın ilk 10 yılına göre son 10 yılındaki gelişimi, şokları öğrenmesi)*")
st.sidebar.metric("İlk 10 Yıl Hasarı (Acemilik)", f"{ilk_yari_a:,.0f} Ton")
st.sidebar.metric("Son 10 Yıl Hasarı (Ustalık)", f"{ikinci_yari_a:,.0f} Ton")
st.sidebar.metric("KENDİNE GÖRE KAZANÇ", f"%{ogrenme_skoru:.2f}", delta=f"%{ogrenme_skoru:.2f} Daha Etkili Şok Emici", delta_color="normal" if ogrenme_skoru > 0 else "inverse")
st.sidebar.markdown("---")

nodes_meta, edges_meta = load_graph_structure()

def finansal_analiz_yap(f_toplam, a_toplam, db_conn):
    BIRIM_CEZA_MALIYETI = 120    # Ton başına günlük gecikme cezası ($)
    BIRIM_INSAAT_MALIYETI = 4500 # Kapasite artırma maliyeti ($/Ton)

    kurtarilan_tonaj = f_toplam - a_toplam
    brut_tasarruf = kurtarilan_tonaj * BIRIM_CEZA_MALIYETI

    df_kapasite = pd.read_sql("SELECT a_kapasite FROM logs", db_conn)
    
    if not df_kapasite.empty and 'a_kapasite' in df_kapasite.columns:
        baslangic_kap = df_kapasite['a_kapasite'].iloc[0]
        max_kap = df_kapasite['a_kapasite'].max()
        toplam_yatirim = (max_kap - baslangic_kap) * BIRIM_INSAAT_MALIYETI
    else:
        toplam_yatirim = 0
        
    net_kazanc = brut_tasarruf - toplam_yatirim
    return brut_tasarruf, toplam_yatirim, net_kazanc

brut, yatirim, net = finansal_analiz_yap(kuyruk_f_toplam, kuyruk_a_toplam, conn)

def format_tr(sayi):
    return f"{int(sayi):,}".replace(',', '.')

st.markdown("### 20 Yıllık Stratejik ROI Raporu")
f1, f2, f3 = st.columns(3)

f1.metric("Toplam Risk Tasarrufu", f"${format_tr(brut)}", help="Kuyrukta beklemeyen yükün kurtardığı ceza bedeli.")
f2.metric("Altyapı Yatırım (CapEx)", f"${format_tr(yatirim)}", help="Kriz anlarında artırılan kalıcı kapasite maliyeti.")

roi_yuzdesi = (net / yatirim) * 100 if yatirim > 0 else 0
f3.metric(
    "NET EKONOMİK KAZANÇ", 
    f"${format_tr(net)}", 
    delta=f"↑ %{format_tr(roi_yuzdesi)} ROI", 
    delta_color="normal"
)
st.markdown("---")

# Ana Kontrolcü: Zaman Kaydırıcısı
secilen_gun = int(st.slider("Zaman Çizelgesi (Gün)", min_value=1, max_value=int(toplam_gun), value=1))

# --- 3. KARDİYOVASKÜLER EKRANLAR (CANLI METRİKLER) ---
st.subheader(f"Simülasyon Günü: {secilen_gun}")

gunluk_log = pd.read_sql("SELECT * FROM logs WHERE gun = ?", conn, params=(secilen_gun,)).iloc[0]
aktif_soklar = pd.read_sql("SELECT * FROM events WHERE gun <= ? AND (gun + sure) >= ?", conn, params=(secilen_gun, secilen_gun))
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
    st.success("Antikırılgan Ağ (J-Skoru + Hafıza + Evrim)")
    a_kuyruk = gunluk_log["a_kuyruk"]
    a_stres = gunluk_log["a_stres"]
    st.metric("Bekleyen Yük (Kuyruk)", f"{a_kuyruk:,.0f} Ton", delta=f"{k_kuyruk - a_kuyruk:,.0f} Ton Kurtarıldı", delta_color="normal")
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

st.markdown("---")
st.markdown("**Tam Spektrum Günlük Yığılma Verisi (Sansürsüz Şok Tablosu)**")
st.line_chart(downsampled_df[["Geleneksel Ağ (Ton)", "Antikırılgan Ağ (Ton)"]], color=["#ff4b4b", "#00cc66"])
