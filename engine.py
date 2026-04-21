import json
import math
import random
import networkx as nx
import sqlite3

class ExtremeChaosEngine:
    def __init__(self):
        # Şehir bazlı risk matrisi (0.0 - 1.0)
        self.risk_profilleri = {
            "Mersin":        {"kar": 0.0, "sel": 0.8, "yangın": 0.9, "deprem": 0.2},
            "İskenderun":    {"kar": 0.01, "sel": 0.7, "yangın": 0.6, "deprem": 0.6},
            "Adana":         {"kar": 0.02, "sel": 0.6, "yangın": 0.8, "deprem": 0.5},
            "Kahramanmaraş": {"kar": 0.7, "sel": 0.3, "yangın": 0.2, "deprem": 1.0}, # 2 yıl döngü
            "Gaziantep":     {"kar": 0.4, "sel": 0.2, "yangın": 0.3, "deprem": 0.7},
            "Kayseri":       {"kar": 0.9, "sel": 0.1, "yangın": 0.1, "deprem": 0.3},
            "Konya":         {"kar": 0.8, "sel": 0.1, "yangın": 0.1, "deprem": 0.1}
        }

    def bugun_ne_oldu(self, gun, aktif_hatlar, aktif_dugumler):
        yeni_soklar = []
        ay = ((gun - 1) % 365) // 30 + 1
        mevsim = "KIŞ" if ay in [12, 1, 2] else "YAZ" if ay in [6, 7, 8] else "BAHAR"

        # 1. MEVSİMSEL ŞOKLAR
        for sehir in aktif_dugumler:
            profil = self.risk_profilleri.get(sehir, {"kar": 0.1, "sel": 0.1, "yangın": 0.1, "deprem": 0.1})
            
            # KIŞ: Kar ve Don (Maraş/Kayseri/Konya ağırlıklı)
            if mevsim == "KIŞ" and random.random() < (profil["kar"] * 0.02):
                yeni_soklar.append(self._sok_ureteci(gun, "KAR", sehir, random.randint(3, 7), "kapasite_yari_yariya"))
            
            # YAZ: Yangın ve Aşırı Isı (Mersin/Adana ağırlıklı)
            if mevsim == "YAZ" and random.random() < (profil["yangın"] * 0.015):
                yeni_soklar.append(self._sok_ureteci(gun, "YANGIN", sehir, random.randint(2, 5), "kapasite_yari_yariya"))

            # BAHAR: Sel ve Su Taşkını (Mersin/İskenderun/Adana ağırlıklı)
            if mevsim == "BAHAR" and random.random() < (profil["sel"] * 0.02):
                yeni_soklar.append(self._sok_ureteci(gun, "SEL", sehir, random.randint(1, 4), "kapanma"))

        # 2. SİSMİK ŞOKLAR (Maraş 2 Yıl Döngüsü)
        # Maraş için her 730 günde bir risk %90'a çıkar
        for sehir in aktif_dugumler:
            profil = self.risk_profilleri.get(sehir, {})
            base_deprem_riski = 0.0005 # Genel düşük ihtimal
            
            if sehir == "Kahramanmaraş" and (gun % 730 == 0):
                if random.random() < 0.9: # Periyodik büyük deprem
                    yeni_soklar.append(self._sok_ureteci(gun, "DEPREM-MAJOR", sehir, random.randint(30, 60), "kapanma"))
            
            elif random.random() < (base_deprem_riski * profil.get("deprem", 0.1)):
                yeni_soklar.append(self._sok_ureteci(gun, "DEPREM-MINOR", sehir, random.randint(10, 20), "kapanma"))

        return yeni_soklar

    def _sok_ureteci(self, gun, tip, sehir, sure, etki):
        return {
            "id": f"{tip}-{gun}-{sehir[:3].upper()}",
            "gun": gun,
            "tip": tip,
            "sok_tipi": "sistemik" if tip != "DEPREM-MAJOR" else "yapisal",
            "hedef_tipi": "dugum",
            "hedef_id": [sehir],
            "lokasyon": sehir,
            "sure_gun": sure,
            "bitis_gunu": gun + sure,
            "etki": etki
        }

class LogisticsNetwork:
    def __init__(self, is_antifragile=True):
        self.graph = nx.MultiDiGraph()
        self.is_antifragile = is_antifragile
        self.aktif_soklar = []
        self._build_network()
        self.t_max = 10.0
        self.c_max = 500.0
        
        self.lambda_sok = 0.8
        self.lambda_sifa = 0.20
        self.epsilon = 0.15

    def _build_network(self):
        with open('data/nodes.json', 'r', encoding='utf-8') as f: nodes = json.load(f)
        for n in nodes: self.graph.add_node(n['id'], **n)
            
        with open('data/edges.json', 'r', encoding='utf-8') as f: edges = json.load(f)
        for e in edges:
            self.graph.add_edge(e['kaynak'], e['hedef'], key=e['mod'], 
                                id=e['id'], sure_saat=e['sure_saat'], maliyet=e.get('maliyet', 100), 
                                kapasite_ton=e['kapasite_ton'], baz_kapasite=e['kapasite_ton'], 
                                mevcut_kapasite=e['kapasite_ton'], temel_risk=e['temel_risk'], 
                                guncel_risk=e['temel_risk'], mod=e['mod'], gamma=1.5 if e['mod']=='DEMIRYOLU' else 0.8)

    def gunluk_kapasiteleri_sifirla(self, S_global=0.1):
        seferberlik = 1.5 if (self.is_antifragile and S_global > 0.7) else 1.0

        for u, v, key, data in self.graph.edges(keys=True, data=True):
            daralma = 0
            for s in self.aktif_soklar:
                if s['hedef_tipi'] == 'kenar' and s['hedef_id'][0] == data['id']:
                    daralma = max(daralma, 1.0 if s['etki'] == 'kapanma' else 0.5)
                elif s['hedef_tipi'] == 'dugum' and (u in s['hedef_id'] or v in s['hedef_id']):
                    daralma = max(daralma, 1.0 if s['etki'] == 'kapanma' else 0.5)
            
            gunluk_aloke_edilen = int((data['kapasite_ton'] * 1.15) * seferberlik * (1 - daralma))
            data['mevcut_kapasite'] = gunluk_aloke_edilen
            data['gunluk_baslangic'] = gunluk_aloke_edilen

    def rotalama_agirliklarini_hesapla(self, S_global, alpha_paket, prev_mode=None):
        for u, v, key, data in self.graph.edges(keys=True, data=True):
            if data['mevcut_kapasite'] <= 1:
                data['weight'] = 999999
                continue
                
            if self.is_antifragile:
                k_S = 4.0 - (3.0 * S_global)
                beta, w_t, w_c = 0.5 + S_global, 0.4 + (0.5 * S_global), 0.6 - (0.5 * S_global)
                
                baslangic = data.get('gunluk_baslangic', data['kapasite_ton'])
                if baslangic <= 0:
                    U_i = 1.0
                else:
                    U_i = (baslangic - data['mevcut_kapasite']) / baslangic
                U_i = max(0.0, min(U_i, 1.0))
                
                trafik_cezasi = data['gamma'] * (U_i / (1 - U_i + self.epsilon))
                
                P_aktarma = 2.0 if prev_mode and prev_mode != data['mod'] else 0
                
                SLA = alpha_paket * ((w_t * (data['sure_saat'] / self.t_max)) + (w_c * (data['maliyet'] / self.c_max)))
                Risk = beta * math.pow(data['guncel_risk'], k_S)
                data['weight'] = SLA + Risk + trafik_cezasi + P_aktarma
            else:
                data['weight'] = data['sure_saat'] + (data['maliyet'] * 0.1)

    def talebi_islet(self, kaynak, hedef, miktar, S_global, alpha_paket):
        kalan = miktar
        prev_mode = None
        while kalan > 0:
            self.rotalama_agirliklarini_hesapla(S_global, alpha_paket, prev_mode)
            try:
                rota = nx.shortest_path(self.graph, source=kaynak, target=hedef, weight='weight')
                detay = []
                for i in range(len(rota)-1):
                    u, v = rota[i], rota[i+1]
                    key = min(self.graph[u][v], key=lambda k: self.graph[u][v][k].get('weight', 999999))
                    detay.append((u, v, key))
                
                darbogaz = min([self.graph[u][v][k]['mevcut_kapasite'] for u, v, k in detay])
                if darbogaz <= 1: raise nx.NetworkXNoPath
                
                gonderim = min(kalan, 2500, darbogaz) 
                for u, v, k in detay: self.graph[u][v][k]['mevcut_kapasite'] -= gonderim
                kalan -= gonderim
                prev_mode = self.graph[detay[0][0]][detay[0][1]][detay[0][2]]['mod']
            except:
                break
        return kalan # kuyruk döner

    def haftalik_ogrenme(self, aktif_gun):
        if not self.is_antifragile: return
        if aktif_gun % 7 != 0: return

        soktaki_kenar_idleri = set()
        for sok in self.aktif_soklar:
            if sok['hedef_tipi'] == 'kenar' or sok['hedef_tipi'] == 'kenar_grubu':
                soktaki_kenar_idleri.update(sok['hedef_id'])
            elif sok['hedef_tipi'] == 'dugum':
                # Düğüme vuran şoklar ona bağlı kenarları da etkiler
                for he_id in sok['hedef_id']:
                    for u, v, k, d in self.graph.edges(keys=True, data=True):
                        if u == he_id or v == he_id:
                            soktaki_kenar_idleri.add(d['id'])

        for u, v, key, data in self.graph.edges(keys=True, data=True):
            eski_risk = data.get('guncel_risk', data['temel_risk'])
            
            # Şok varsa risk 1.0, yoksa temel_risk
            R_gozlem = 1.0 if data['id'] in soktaki_kenar_idleri else data['temel_risk']
            
            # Asimetrik Geçiş: Krizi hızlı öğren, yavaş unut
            lam = self.lambda_sok if R_gozlem > eski_risk else self.lambda_sifa
            data['guncel_risk'] = round((lam * R_gozlem) + ((1 - lam) * eski_risk), 4)

    def antikirilgan_evrim(self):
        if not self.is_antifragile: return
        
        for u, v, key, data in self.graph.edges(keys=True, data=True):
            if data['kapasite_ton'] <= 0: continue
            
            baslangic = data.get('gunluk_baslangic', data['kapasite_ton'])
            if baslangic <= 0: continue
            doluluk = (baslangic - data['mevcut_kapasite']) / baslangic
            
            if doluluk > 0.85 and data['mevcut_kapasite'] > 0:
                if data['kapasite_ton'] < (data['baz_kapasite'] * 3.0):
                    data['kapasite_ton'] = int(data['kapasite_ton'] * 1.02)
            elif doluluk < 0.40:
                if data['kapasite_ton'] > data['baz_kapasite']:
                    data['kapasite_ton'] = int(data['kapasite_ton'] * 0.995)

def veritabani_hazirla():
    conn = sqlite3.connect('lojistik_merkez.db')
    cursor = conn.cursor()
    cursor.execute("DROP TABLE IF EXISTS logs")
    cursor.execute("DROP TABLE IF EXISTS events")
    cursor.execute("DROP TABLE IF EXISTS evrim")
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS logs (
        gun INTEGER PRIMARY KEY,
        f_kuyruk REAL, a_kuyruk REAL,
        f_stres REAL, a_stres REAL,
        a_kapasite REAL
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS events (
        id TEXT,
        gun INTEGER,
        tip TEXT,
        lokasyon TEXT,
        sure INTEGER,
        etki TEXT,
        PRIMARY KEY (id, gun)
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS evrim (
        gun INTEGER,
        edge_id TEXT,
        kapasite INTEGER
    )''')
    conn.commit()
    return conn

def gunluk_kayit(conn, gun, f_data, a_data, soklar, evrim_raporu, a_kapasite):
    cursor = conn.cursor()
    cursor.execute("INSERT INTO logs VALUES (?, ?, ?, ?, ?, ?)", 
                   (gun, f_data['kuyruk'], a_data['kuyruk'], f_data['stres'], a_data['stres'], a_kapasite))
    
    for sok in soklar:
        cursor.execute("INSERT OR IGNORE INTO events VALUES (?, ?, ?, ?, ?, ?)",
                       (sok['id'], gun, sok['tip'], sok.get('lokasyon', ''), sok['sure_gun'], sok.get('etki', '')))
                       
    for edge_id, kapasite in evrim_raporu.items():
        cursor.execute("INSERT INTO evrim VALUES (?, ?, ?)", (gun, edge_id, kapasite))

# --- 20 YILLIK SİMÜLASYON MOTORU (GÖLGE İKİZ TESTİ) ---
if __name__ == "__main__":
    print("[ SİMÜLASYON BAŞLATILIYOR: 20 YIL, GÖLGE İKİZ PROTOKOLÜ ]")
    
    nw_fragile = LogisticsNetwork(is_antifragile=False)
    nw_antifragile = LogisticsNetwork(is_antifragile=True)
    chaos_engine = ExtremeChaosEngine()
    
    conn = veritabani_hazirla()
    
    with open('data/demand.json', 'r', encoding='utf-8') as f: demand_model = json.load(f)
    
    kuyruk_fragile_toplam = 0
    kuyruk_anti_toplam = 0
    
    backlog_fragile = {}
    backlog_anti = {}
    
    S_anti, S_fragile = 0.1, 0.1

    for gun in range(1, 7301):
        edges_data_f = [(u, v, d) for u, v, k, d in nw_fragile.graph.edges(keys=True, data=True)]
        bugunku_soklar = chaos_engine.bugun_ne_oldu(gun, edges_data_f, nw_fragile.graph.nodes())
        
        for nw in [nw_fragile, nw_antifragile]:
            nw.aktif_soklar = [s for s in nw.aktif_soklar if s.get('bitis_gunu', 0) > gun]
            for sok in bugunku_soklar:
                s_kopya = sok.copy()
                s_kopya['bitis_gunu'] = gun + s_kopya['sure_gun']
                nw.aktif_soklar.append(s_kopya)
                
            nw.gunluk_kapasiteleri_sifirla(S_anti if nw.is_antifragile else S_fragile)

        gunluk_talepler = []
        ay = ((gun - 1) % 365) // 30 + 1
        mevsim_kat = demand_model['mevsim_katsayilari'].get(str(ay), 1.0)
        
        for baz in demand_model['baz_talepler']:
            # Talep gürültüsü
            gurultu = random.uniform(0.95, 1.10) # +/- %5 ile %10 arası organik nabız
            miktar = int(baz['miktar'] * mevsim_kat * gurultu)
            gunluk_talepler.append({"kaynak": baz['kaynak'], "hedef": baz['hedef'], "miktar": miktar, "alpha": 2.0 if baz.get('kritik') else 1.0})

        gunluk_kuyruk_f = 0
        gunluk_kuyruk_a = 0
        
        for t in gunluk_talepler:
            k, h = t['kaynak'], t['hedef']
            alpha = t['alpha']
            
            gecmis_f = backlog_fragile.get((k, h), 0)
            gercek_miktar_f = t['miktar'] + gecmis_f
            kalan_f = nw_fragile.talebi_islet(k, h, gercek_miktar_f, S_fragile, alpha)
            backlog_fragile[(k, h)] = kalan_f
            gunluk_kuyruk_f += kalan_f
            
            gecmis_a = backlog_anti.get((k, h), 0)
            gercek_miktar_a = t['miktar'] + gecmis_a
            kalan_a = nw_antifragile.talebi_islet(k, h, gercek_miktar_a, S_anti, alpha)
            backlog_anti[(k, h)] = kalan_a
            gunluk_kuyruk_a += kalan_a
            
        kuyruk_fragile_toplam += gunluk_kuyruk_f
        kuyruk_anti_toplam += gunluk_kuyruk_a
        
        S_fragile = (0.7 * S_fragile) + (0.3 * min(gunluk_kuyruk_f / 50000.0, 1.0))
        S_anti = (0.7 * S_anti) + (0.3 * min(gunluk_kuyruk_a / 50000.0, 1.0))

        nw_antifragile.antikirilgan_evrim()
        nw_antifragile.haftalik_ogrenme(gun) 

        f_data = {"kuyruk": gunluk_kuyruk_f, "stres": round(S_fragile, 4)}
        a_data = {"kuyruk": gunluk_kuyruk_a, "stres": round(S_anti, 4)}
        evrim_raporu = {d['id']: d['kapasite_ton'] for _,_,_, d in nw_antifragile.graph.edges(keys=True, data=True) if d['kapasite_ton'] > d['baz_kapasite']}
        toplam_kapasite_a = sum(d['kapasite_ton'] for _, _, _, d in nw_antifragile.graph.edges(keys=True, data=True))
        
        gunluk_kayit(conn, gun, f_data, a_data, bugunku_soklar, evrim_raporu, toplam_kapasite_a)

        if gun % 365 == 0:
            conn.commit()
            print(f"Yıl {gun//365} Tamamlandı. Geleneksel Ağ Kuyruk: {gunluk_kuyruk_f:,} t | Antikırılgan Ağ Kuyruk: {gunluk_kuyruk_a:,} t", flush=True)

    af_net_kazanc = ((kuyruk_fragile_toplam - kuyruk_anti_toplam) / kuyruk_fragile_toplam) * 100 if kuyruk_fragile_toplam > 0 else 0
    print("\n" + "="*50)
    print("JÜRİ RAPORU: 20 YILLIK GÖLGE İKİZ TESTİ SONUCU")
    print("="*50)
    print(f"Geleneksel Ağ Toplam Yığılma : {kuyruk_fragile_toplam:,} Ton")
    print(f"Antikırılgan Ağ Toplam Yığılma: {kuyruk_anti_toplam:,} Ton")
    print(f"EVRİMSEL KAZANÇ (AF SKORU)   : %{af_net_kazanc:.2f}")
    print("="*50)

    conn.close()
    print("VERİ MÜHÜRLENDİ: lojistik_merkez.db oluşturuldu. Arayüz için hazır.")
