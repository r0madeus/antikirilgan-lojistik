import argparse
import json
import math
import random
import sqlite3
from dataclasses import dataclass, replace

import networkx as nx


# Tons shipped per step in "interleaved" allocation; also the granularity at
# which demands compete for capacity within one day.
CHUNK_TONS = 250

ALLOCATION_MODES = ("sequential", "interleaved")

# When a day's new shocks become known.  "known" reveals them before routing
# (original behaviour); "in_transit" reveals them after routing so they only
# hit freight that is already on the road.
SHOCK_TIMINGS = ("known", "in_transit")


@dataclass(frozen=True)
class SimConfig:
    """Feature flags for one simulated network."""

    name: str
    smart_routing: bool = False
    risk_learning: bool = False
    capacity_growth: bool = False
    mobilization: bool = False
    # How the demands of one day share capacity.  "sequential" ships each
    # demand in full before looking at the next one (original, greedy
    # behaviour); "interleaved" lets all demands compete in round-robin
    # chunks of at most CHUNK_TONS tons.
    allocation: str = "sequential"
    # Whether the day's shocks are known before freight is routed ("known",
    # original behaviour) or revealed only after routing ("in_transit").
    shock_timing: str = "known"
    # Multiplier applied to edge capacity when mobilization triggers (only
    # used when ``mobilization`` is on).  The default matches the historical
    # hard-coded 1.5.
    mobilization_factor: float = 1.5
    # Per-day growth factor antikirilgan_evrim applies to busy edges (only
    # used when ``capacity_growth`` is on).  The default matches the
    # historical hard-coded 1.02.
    growth_rate: float = 1.02

    def __post_init__(self):
        if self.allocation not in ALLOCATION_MODES:
            raise ValueError(
                f"allocation must be one of {ALLOCATION_MODES}, "
                f"got {self.allocation!r}"
            )
        if self.shock_timing not in SHOCK_TIMINGS:
            raise ValueError(
                f"shock_timing must be one of {SHOCK_TIMINGS}, "
                f"got {self.shock_timing!r}"
            )


# Preset configurations used to separate the effects of each feature.
BASELINE = SimConfig(name="BASELINE")
ROUTING = SimConfig(name="ROUTING", smart_routing=True)
ROUTING_LEARNING = SimConfig(
    name="ROUTING_LEARNING", smart_routing=True, risk_learning=True
)
CAPACITY_ONLY = SimConfig(
    name="CAPACITY_ONLY", capacity_growth=True, mobilization=True
)
# FULL without risk learning: isolates what learning adds on top of capacity.
ROUTING_CAPACITY = SimConfig(
    name="ROUTING_CAPACITY",
    smart_routing=True,
    capacity_growth=True,
    mobilization=True,
)
FULL = SimConfig(
    name="FULL",
    smart_routing=True,
    risk_learning=True,
    capacity_growth=True,
    mobilization=True,
)


class ExtremeChaosEngine:
    def __init__(self, rng, rate_scale=1.0, duration_scale=1.0):
        # Şehir bazlı risk matrisi (0.0 - 1.0)
        self.rng = rng
        # Sensitivity knobs: ``rate_scale`` multiplies every shock probability
        # threshold, ``duration_scale`` stretches/compresses every shock
        # duration.  Both default to 1.0, which leaves every random draw and
        # result byte-identical to the historical behaviour.
        self.rate_scale = rate_scale
        self.duration_scale = duration_scale
        self.risk_profilleri = {
            "Mersin":        {"kar": 0.0, "sel": 0.8, "yangın": 0.9, "deprem": 0.2},
            "İskenderun":    {"kar": 0.01, "sel": 0.7, "yangın": 0.6, "deprem": 0.6},
            "Adana":         {"kar": 0.02, "sel": 0.6, "yangın": 0.8, "deprem": 0.5},
            "Kahramanmaraş": {"kar": 0.7, "sel": 0.3, "yangın": 0.2, "deprem": 1.0}, # 2 yıl döngü
            "Gaziantep":     {"kar": 0.4, "sel": 0.2, "yangın": 0.3, "deprem": 0.7},
            "Kayseri":       {"kar": 0.9, "sel": 0.1, "yangın": 0.1, "deprem": 0.3},
            "Konya":         {"kar": 0.8, "sel": 0.1, "yangın": 0.1, "deprem": 0.1}
        }

    def _scale_threshold(self, threshold):
        """Scale a shock probability threshold by ``rate_scale``, capped at 1.

        With the default ``rate_scale`` of 1.0 the value is returned unchanged
        so the random draws stay bit-for-bit identical.
        """
        if self.rate_scale == 1.0:
            return threshold
        return min(1.0, threshold * self.rate_scale)

    def _scale_duration(self, duration):
        """Scale a shock duration by ``duration_scale``.

        The underlying ``rng.randint`` call is made by the caller with the same
        arguments as before; only its result is adjusted, and only when the
        scale differs from 1.0 (so the default path is exact).
        """
        if self.duration_scale == 1.0:
            return duration
        return max(1, int(round(duration * self.duration_scale)))

    def bugun_ne_oldu(self, gun, aktif_dugumler):
        yeni_soklar = []
        ay = ((gun - 1) % 365) // 30 + 1
        mevsim = "KIŞ" if ay in [12, 1, 2] else "YAZ" if ay in [6, 7, 8] else "BAHAR"

        # 1. MEVSİMSEL ŞOKLAR
        for sehir in aktif_dugumler:
            profil = self.risk_profilleri.get(sehir, {"kar": 0.1, "sel": 0.1, "yangın": 0.1, "deprem": 0.1})
            
            # KIŞ: Kar ve Don (Maraş/Kayseri/Konya ağırlıklı)
            if mevsim == "KIŞ" and self.rng.random() < self._scale_threshold(profil["kar"] * 0.02):
                yeni_soklar.append(self._sok_ureteci(gun, "KAR", sehir, self._scale_duration(self.rng.randint(3, 7)), "kapasite_yari_yariya"))
            
            # YAZ: Yangın ve Aşırı Isı (Mersin/Adana ağırlıklı)
            if mevsim == "YAZ" and self.rng.random() < self._scale_threshold(profil["yangın"] * 0.015):
                yeni_soklar.append(self._sok_ureteci(gun, "YANGIN", sehir, self._scale_duration(self.rng.randint(2, 5)), "kapasite_yari_yariya"))

            # BAHAR: Sel ve Su Taşkını (Mersin/İskenderun/Adana ağırlıklı)
            if mevsim == "BAHAR" and self.rng.random() < self._scale_threshold(profil["sel"] * 0.02):
                yeni_soklar.append(self._sok_ureteci(gun, "SEL", sehir, self._scale_duration(self.rng.randint(1, 4)), "kapanma"))

        # 2. SİSMİK ŞOKLAR (Maraş 2 Yıl Döngüsü)
        # Maraş için her 730 günde bir risk %90'a çıkar
        for sehir in aktif_dugumler:
            profil = self.risk_profilleri.get(sehir, {})
            base_deprem_riski = 0.0005 # Genel düşük ihtimal
            
            if sehir == "Kahramanmaraş" and (gun % 730 == 0):
                if self.rng.random() < self._scale_threshold(0.9): # Periyodik büyük deprem
                    yeni_soklar.append(self._sok_ureteci(gun, "DEPREM-MAJOR", sehir, self._scale_duration(self.rng.randint(30, 60)), "kapanma"))
            
            elif self.rng.random() < self._scale_threshold(base_deprem_riski * profil.get("deprem", 0.1)):
                yeni_soklar.append(self._sok_ureteci(gun, "DEPREM-MINOR", sehir, self._scale_duration(self.rng.randint(10, 20)), "kapanma"))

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


def generate_shocks(seed, days, nodes, rate_scale=1.0, duration_scale=1.0):
    """Pre-generate all shocks for a seed, independent of any network state.

    ``nodes`` may be an iterable of node ids or node dictionaries (as loaded
    from data/nodes.json).

    ``rate_scale`` multiplies every shock probability threshold and
    ``duration_scale`` scales every shock duration.  Both default to 1.0,
    which reproduces the historical draws exactly.
    """
    rng = random.Random(seed)
    chaos_engine = ExtremeChaosEngine(
        rng, rate_scale=rate_scale, duration_scale=duration_scale
    )
    city_ids = [node["id"] if isinstance(node, dict) else node for node in nodes]
    return {
        day: chaos_engine.bugun_ne_oldu(day, city_ids)
        for day in range(1, days + 1)
    }


def generate_demand(seed, days, demand_model, scale=1.0):
    """Pre-generate all demand entries for a seed using a separate RNG stream.

    ``scale`` multiplies every demand amount before it is truncated to an
    integer.  The random draws themselves are unchanged, so ``scale=1.0``
    (the default) reproduces the historical demand exactly.
    """
    rng = random.Random(seed + 1)
    daily_demand = {}
    for day in range(1, days + 1):
        month = ((day - 1) % 365) // 30 + 1
        season_factor = demand_model["mevsim_katsayilari"].get(str(month), 1.0)
        entries = []
        for base in demand_model["baz_talepler"]:
            # Talep gürültüsü
            noise = rng.uniform(0.95, 1.10)  # +/- %5 ile %10 arası organik nabız
            amount = int(base["miktar"] * season_factor * noise * scale)
            entries.append({
                "kaynak": base["kaynak"],
                "hedef": base["hedef"],
                "miktar": amount,
                "alpha": 2.0 if base.get("kritik") else 1.0,
            })
        daily_demand[day] = entries
    return daily_demand


class LogisticsNetwork:
    def __init__(self, config):
        self.graph = nx.MultiDiGraph()
        self.config = config
        self.aktif_soklar = []
        self._build_network()
        self.t_max = 10.0
        self.c_max = 500.0
        
        self.lambda_sok = 0.8
        self.lambda_sifa = 0.20
        self.epsilon = 0.15
        # When set to a list, ship_once records every successful shipment here
        # so the caller can apply in-transit damage afterwards.
        self.shipment_log = None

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

    @staticmethod
    def _edge_shock_effect(shock, u, v, data):
        """Capacity reduction one shock imposes on the edge ``(u, v, data)``.

        This is the single damage rule shared by gunluk_kapasiteleri_sifirla
        and the in-transit damage step.
        """
        if shock['hedef_tipi'] == 'kenar' and shock['hedef_id'][0] == data['id']:
            return 1.0 if shock['etki'] == 'kapanma' else 0.5
        if shock['hedef_tipi'] == 'dugum' and (
            u in shock['hedef_id'] or v in shock['hedef_id']
        ):
            return 1.0 if shock['etki'] == 'kapanma' else 0.5
        return 0.0

    def gunluk_kapasiteleri_sifirla(self, S_global=0.1):
        seferberlik = (
            self.config.mobilization_factor
            if (self.config.mobilization and S_global > 0.7)
            else 1.0
        )

        for u, v, key, data in self.graph.edges(keys=True, data=True):
            daralma = 0
            for s in self.aktif_soklar:
                daralma = max(daralma, self._edge_shock_effect(s, u, v, data))
            
            gunluk_aloke_edilen = int((data['kapasite_ton'] * 1.15) * seferberlik * (1 - daralma))
            data['mevcut_kapasite'] = gunluk_aloke_edilen
            data['gunluk_baslangic'] = gunluk_aloke_edilen

        return seferberlik > 1.0

    def _in_transit_damage(self, edges, todays_shocks):
        """Worst capacity reduction today's shocks inflict on a shipment.

        ``edges`` is the list of ``(u, v, key)`` triples recorded in the
        shipment log.  The damage is the maximum effect over those edges, so
        a fully closed edge dominates a half-capacity one.
        """
        damage = 0.0
        for u, v, key in edges:
            data = self.graph[u][v][key]
            for shock in todays_shocks:
                damage = max(damage, self._edge_shock_effect(shock, u, v, data))
        return damage

    def rotalama_agirliklarini_hesapla(self, S_global, alpha_paket):
        for u, v, key, data in self.graph.edges(keys=True, data=True):
            if data['mevcut_kapasite'] <= 1:
                data['weight'] = 999999
                continue
                
            if self.config.smart_routing:
                k_S = 4.0 - (3.0 * S_global)
                beta, w_t, w_c = 0.5 + S_global, 0.4 + (0.5 * S_global), 0.6 - (0.5 * S_global)
                
                baslangic = data.get('gunluk_baslangic', data['kapasite_ton'])
                if baslangic <= 0:
                    U_i = 1.0
                else:
                    U_i = (baslangic - data['mevcut_kapasite']) / baslangic
                U_i = max(0.0, min(U_i, 1.0))
                
                trafik_cezasi = data['gamma'] * (U_i / (1 - U_i + self.epsilon))
                
                # The old cross-shipment transfer penalty (P_aktarma) has been
                # removed entirely: mode is a property of a route, not of the
                # previous shipment's first edge.
                SLA = alpha_paket * ((w_t * (data['sure_saat'] / self.t_max)) + (w_c * (data['maliyet'] / self.c_max)))
                Risk = beta * math.pow(data['guncel_risk'], k_S)
                data['weight'] = SLA + Risk + trafik_cezasi
            else:
                data['weight'] = data['sure_saat'] + (data['maliyet'] * 0.1)

    def ship_once(self, kaynak, hedef, max_tons, S_global, alpha_paket):
        """Ship at most ``max_tons`` tons once along the current best path.

        Edge weights are recomputed from the current network state, the
        shortest path is selected, and the bottleneck capacity of that path
        limits the shipment.  Returns the number of tons actually shipped
        (``0`` when no usable path exists, i.e. the bottleneck is ``<= 1``).

        There is no cross-shipment mode-transfer penalty: each route is
        evaluated independently from the current network state.
        """
        if max_tons <= 0:
            return 0

        self.rotalama_agirliklarini_hesapla(S_global, alpha_paket)
        try:
            rota = nx.shortest_path(self.graph, source=kaynak, target=hedef, weight='weight')
            detay = []
            for i in range(len(rota)-1):
                u, v = rota[i], rota[i+1]
                key = min(self.graph[u][v], key=lambda k: self.graph[u][v][k].get('weight', 999999))
                detay.append((u, v, key))

            darbogaz = min([self.graph[u][v][k]['mevcut_kapasite'] for u, v, k in detay])
            if darbogaz <= 1:
                return 0

            gonderim = min(max_tons, darbogaz)
            for u, v, k in detay: self.graph[u][v][k]['mevcut_kapasite'] -= gonderim
            if self.shipment_log is not None:
                self.shipment_log.append({
                    "pair": (kaynak, hedef),
                    "edges": list(detay),
                    "tons": gonderim,
                })
            return gonderim
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return 0

    def talebi_islet(self, kaynak, hedef, miktar, S_global, alpha_paket):
        """Ship a whole demand in consecutive batches of up to 2500 tons.

        This is the original sequential behaviour: each call keeps routing
        the remaining amount until it is done or no path is left, returning
        the unshipped remainder as backlog.
        """
        kalan = miktar
        while kalan > 0:
            gonderim = self.ship_once(kaynak, hedef, min(kalan, 2500), S_global, alpha_paket)
            if gonderim <= 0:
                break
            kalan -= gonderim
        return kalan # kuyruk döner

    def haftalik_ogrenme(self, aktif_gun):
        # Risk learning is independent of the routing flag. It only affects
        # behaviour when smart_routing also uses guncel_risk in the weights.
        if not self.config.risk_learning: return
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
        if not self.config.capacity_growth: return
        
        for u, v, key, data in self.graph.edges(keys=True, data=True):
            if data['kapasite_ton'] <= 0: continue
            
            baslangic = data.get('gunluk_baslangic', data['kapasite_ton'])
            if baslangic <= 0: continue
            doluluk = (baslangic - data['mevcut_kapasite']) / baslangic
            
            if doluluk > 0.85 and data['mevcut_kapasite'] > 0:
                if data['kapasite_ton'] < (data['baz_kapasite'] * 3.0):
                    data['kapasite_ton'] = int(
                        data['kapasite_ton'] * self.config.growth_rate
                    )
            elif doluluk < 0.40:
                if data['kapasite_ton'] > data['baz_kapasite']:
                    data['kapasite_ton'] = int(data['kapasite_ton'] * 0.995)


def run_simulation(config, shocks, demand, days=7300, on_day=None):
    """Run one network over pre-generated inputs.

    ``shocks`` and ``demand`` are day-indexed mappings produced once per seed,
    so every config sees exactly the same inputs. The optional ``on_day``
    callback is invoked as ``on_day(day, record, shocks_for_day)`` after each
    simulated day; ``record`` contains backlog, stress, total_capacity,
    mobilized, evolution and in_transit_lost.

    ``config.allocation`` selects how a day's demands share capacity:
    ``"sequential"`` (default) ships each demand in full before the next one,
    ``"interleaved"`` lets all demands compete in round-robin chunks.

    ``config.shock_timing`` selects when a day's shocks are revealed:
    ``"known"`` (default) before routing, ``"in_transit"`` after routing so
    they damage the shipments already on the road and add the lost tons to
    that pair's backlog.
    """
    nw = LogisticsNetwork(config)
    pending_backlog = {}
    S_global = 0.1

    backlog_series = []
    stress_series = []
    capacity_series = []
    mobilized_series = []
    evolution_series = []
    in_transit_lost_series = []

    for gun in range(1, days + 1):
        nw.aktif_soklar = [s for s in nw.aktif_soklar if s.get('bitis_gunu', 0) > gun]
        in_transit = config.shock_timing == "in_transit"
        todays_shocks = []
        if in_transit:
            # Today's shocks are not revealed yet: capacity is set from the
            # shocks that were already active before today only, and every
            # successful shipment is recorded so it can be damaged below.
            nw.shipment_log = []
        else:
            for shock in shocks.get(gun, []):
                shock_copy = shock.copy()
                shock_copy['bitis_gunu'] = gun + shock_copy['sure_gun']
                nw.aktif_soklar.append(shock_copy)

        # This uses the stress level from the end of the previous day.
        mobilized = nw.gunluk_kapasiteleri_sifirla(S_global)

        daily_backlog = 0
        if config.allocation == "interleaved":
            # Incremental assignment: all demands of the day compete for the
            # same capacity in round-robin chunks instead of each demand
            # emptying the network before the next one is looked at.  A
            # demand is identified by its (source, target) pair, which is
            # also the key of the carried backlog; duplicate entries for the
            # same pair are merged so their backlog is never counted twice.
            work = []
            index_by_pair = {}
            for demand_entry in demand.get(gun, []):
                source, target = demand_entry['kaynak'], demand_entry['hedef']
                pair = (source, target)
                alpha = demand_entry['alpha']
                if pair in index_by_pair:
                    item = work[index_by_pair[pair]]
                    item['remaining'] += demand_entry['miktar']
                    item['alpha'] = max(item['alpha'], alpha)
                else:
                    index_by_pair[pair] = len(work)
                    work.append({
                        'kaynak': source,
                        'hedef': target,
                        # Amount due today: fresh demand plus the backlog
                        # carried over from previous days for this pair.
                        'remaining': demand_entry['miktar'] + pending_backlog.get(pair, 0),
                        'alpha': alpha,
                        'blocked': False,
                    })
            # Critical demands (alpha > 1) first, then the rest; the sort is
            # stable, so both groups keep their original file order.
            work.sort(key=lambda item: 0 if item['alpha'] > 1 else 1)

            active = [item for item in work if item['remaining'] > 0]
            while active:
                for item in active:
                    shipped = nw.ship_once(
                        item['kaynak'], item['hedef'],
                        min(CHUNK_TONS, item['remaining']),
                        S_global, item['alpha'],
                    )
                    if shipped <= 0:
                        # No usable path (bottleneck <= 1 or no route at
                        # all): the demand stays back for the rest of the day.
                        item['blocked'] = True
                    else:
                        item['remaining'] -= shipped
                active = [
                    item for item in active
                    if item['remaining'] > 0 and not item['blocked']
                ]

            for item in work:
                pending_backlog[(item['kaynak'], item['hedef'])] = item['remaining']
                daily_backlog += item['remaining']
        else:
            for demand_entry in demand.get(gun, []):
                source, target = demand_entry['kaynak'], demand_entry['hedef']
                previous_backlog = pending_backlog.get((source, target), 0)
                actual_amount = demand_entry['miktar'] + previous_backlog
                remaining = nw.talebi_islet(
                    source, target, actual_amount, S_global, demand_entry['alpha']
                )
                pending_backlog[(source, target)] = remaining
                daily_backlog += remaining

        in_transit_lost = 0
        if in_transit:
            # Reveal today's shocks now: from this point on they are active
            # (capacity, risk learning) exactly as in the "known" branch.
            for shock in shocks.get(gun, []):
                shock_copy = shock.copy()
                shock_copy['bitis_gunu'] = gun + shock_copy['sure_gun']
                nw.aktif_soklar.append(shock_copy)
                todays_shocks.append(shock_copy)

            # Damage the shipments that were already on the road: each one
            # loses the share of its tons implied by the worst edge hit by a
            # shock that started today, and the lost tons go back to backlog.
            for shipment in nw.shipment_log:
                damage = nw._in_transit_damage(shipment['edges'], todays_shocks)
                returned = int(shipment['tons'] * damage)
                if returned > 0:
                    pair = shipment['pair']
                    pending_backlog[pair] = pending_backlog.get(pair, 0) + returned
                    daily_backlog += returned
                    in_transit_lost += returned

        S_global = (0.7 * S_global) + (0.3 * min(daily_backlog / 50000.0, 1.0))

        nw.antikirilgan_evrim()
        nw.haftalik_ogrenme(gun)

        if in_transit:
            nw.shipment_log = None

        total_capacity = sum(
            data['kapasite_ton']
            for _, _, _, data in nw.graph.edges(keys=True, data=True)
        )
        evolution = {
            data['id']: data['kapasite_ton']
            for _, _, _, data in nw.graph.edges(keys=True, data=True)
            if data['kapasite_ton'] > data['baz_kapasite']
        }

        record = {
            "backlog": daily_backlog,
            "stress": round(S_global, 4),
            "total_capacity": total_capacity,
            "mobilized": mobilized,
            "evolution": evolution,
            "in_transit_lost": in_transit_lost,
        }
        backlog_series.append(record["backlog"])
        stress_series.append(record["stress"])
        capacity_series.append(record["total_capacity"])
        mobilized_series.append(record["mobilized"])
        evolution_series.append(record["evolution"])
        in_transit_lost_series.append(record["in_transit_lost"])

        if on_day is not None:
            on_day(gun, record, shocks.get(gun, []))

    return {
        "backlog": backlog_series,
        "stress": stress_series,
        "total_capacity": capacity_series,
        "mobilized": mobilized_series,
        "evolution": evolution_series,
        "in_transit_lost": in_transit_lost_series,
    }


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
        a_kapasite REAL,
        a_seferberlik INTEGER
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

def gunluk_kayit(conn, gun, f_data, a_data, soklar, evrim_raporu, a_kapasite,
                 mobilized):
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO logs "
        "(gun, f_kuyruk, a_kuyruk, f_stres, a_stres, a_kapasite, a_seferberlik) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            gun, f_data['kuyruk'], a_data['kuyruk'], f_data['stres'],
            a_data['stres'], a_kapasite,
            1 if mobilized else 0,
        ),
    )
    
    for sok in soklar:
        cursor.execute("INSERT OR IGNORE INTO events VALUES (?, ?, ?, ?, ?, ?)",
                       (sok['id'], gun, sok['tip'], sok.get('lokasyon', ''), sok['sure_gun'], sok.get('etki', '')))
                       
    for edge_id, kapasite in evrim_raporu.items():
        cursor.execute("INSERT INTO evrim VALUES (?, ?, ?)", (gun, edge_id, kapasite))

# --- 20 YILLIK SİMÜLASYON MOTORU (GÖLGE İKİZ TESTİ) ---
if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="20-year shadow-twin logistics simulation"
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--days", type=int, default=7300)
    parser.add_argument(
        "--allocation",
        choices=ALLOCATION_MODES,
        default="sequential",
        help="demand allocation mode: sequential ships each demand in full, "
             "interleaved lets all demands compete in chunks "
             "(default: sequential)",
    )
    parser.add_argument(
        "--shock-timing",
        choices=SHOCK_TIMINGS,
        default="known",
        help="when a day's shocks are revealed: known before routing, "
             "in_transit after routing so they hit shipments already on the "
             "road (default: known)",
    )
    args = parser.parse_args()

    print("[ SİMÜLASYON BAŞLATILIYOR: 20 YIL, GÖLGE İKİZ PROTOKOLÜ ]")
    print(
        f"Seed: {args.seed} | Days: {args.days} | Allocation: {args.allocation} "
        f"| Shock timing: {args.shock_timing}"
    )

    baseline_config = replace(
        BASELINE, allocation=args.allocation, shock_timing=args.shock_timing
    )
    full_config = replace(
        FULL, allocation=args.allocation, shock_timing=args.shock_timing
    )

    with open('data/nodes.json', 'r', encoding='utf-8') as f:
        nodes = json.load(f)
    with open('data/demand.json', 'r', encoding='utf-8') as f:
        demand_model = json.load(f)

    node_ids = [node['id'] for node in nodes]
    shocks = generate_shocks(args.seed, args.days, node_ids)
    demand = generate_demand(args.seed, args.days, demand_model)

    conn = veritabani_hazirla()

    baseline = run_simulation(baseline_config, shocks, demand, days=args.days)

    def on_day(gun, full_record, bugunku_soklar):
        f_data = {
            "kuyruk": baseline["backlog"][gun - 1],
            "stres": baseline["stress"][gun - 1],
        }
        a_data = {
            "kuyruk": full_record["backlog"],
            "stres": full_record["stress"],
        }
        gunluk_kayit(
            conn,
            gun,
            f_data,
            a_data,
            bugunku_soklar,
            full_record["evolution"],
            full_record["total_capacity"],
            full_record["mobilized"],
        )

        if gun % 365 == 0:
            conn.commit()
            print(f"Yıl {gun//365} Tamamlandı. Geleneksel Ağ Kuyruk: {f_data['kuyruk']:,} t | Antikırılgan Ağ Kuyruk: {a_data['kuyruk']:,} t", flush=True)

    full = run_simulation(full_config, shocks, demand, days=args.days, on_day=on_day)

    kuyruk_fragile_toplam = sum(baseline["backlog"])
    kuyruk_anti_toplam = sum(full["backlog"])

    conn.commit()
    conn.close()

    af_net_kazanc = ((kuyruk_fragile_toplam - kuyruk_anti_toplam) / kuyruk_fragile_toplam) * 100 if kuyruk_fragile_toplam > 0 else 0
    print("\n" + "="*50)
    print("JÜRİ RAPORU: 20 YILLIK GÖLGE İKİZ TESTİ SONUCU")
    print("="*50)
    print(f"Geleneksel Ağ Toplam Yığılma : {kuyruk_fragile_toplam:,} ton×gün")
    print(f"Antikırılgan Ağ Toplam Yığılma: {kuyruk_anti_toplam:,} ton×gün")
    print(f"EVRİMSEL KAZANÇ (AF SKORU)   : %{af_net_kazanc:.2f}")
    print("="*50)

    print("VERİ MÜHÜRLENDİ: lojistik_merkez.db oluşturuldu. Arayüz için hazır.")
