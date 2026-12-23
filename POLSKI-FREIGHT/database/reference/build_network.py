"""Writes road_network.json: the strategic planning network used by both Rust engines.

Distances are rounded planning values for major corridors, typed in by hand. They are
good enough to price and compare freight, and are not navigation data. Toll rates per
country are planning assumptions for a 40 t Euro VI combination.
"""

import json
from pathlib import Path

N = """
WAW|Warszawa|Warsaw|PL|mazowieckie|52.2297|21.0122
LOD|Łódź|Łódź|PL|łódzkie|51.7592|19.4560
STR|Stryków|Stryków|PL|łódzkie|51.9017|19.6035
POZ|Poznań|Poznań|PL|wielkopolskie|52.4064|16.9252
SWI|Świecko (granica)|Świecko (border)|PL|lubuskie|52.3170|14.6040|border_crossing
TOR|Toruń|Toruń|PL|kujawsko-pomorskie|53.0138|18.5984
BYD|Bydgoszcz|Bydgoszcz|PL|kujawsko-pomorskie|53.1235|18.0084
GDN|Gdańsk|Gdańsk|PL|pomorskie|54.3520|18.6466
GDY|Gdynia|Gdynia|PL|pomorskie|54.5189|18.5305
SZZ|Szczecin|Szczecin|PL|zachodniopomorskie|53.4285|14.5528
KOL|Kołbaskowo (granica)|Kołbaskowo (border)|PL|zachodniopomorskie|53.3300|14.4200|border_crossing
SWK|Świnoujście|Świnoujście|PL|zachodniopomorskie|53.9100|14.2470
ZGA|Zielona Góra|Zielona Góra|PL|lubuskie|51.9356|15.5062
LEG|Legnica|Legnica|PL|dolnośląskie|51.2070|16.1553
WRO|Wrocław|Wrocław|PL|dolnośląskie|51.1079|17.0385
ZGO|Jędrzychowice (granica)|Jędrzychowice (border)|PL|dolnośląskie|51.1800|15.0200|border_crossing
LBW|Lubawka (granica)|Lubawka (border)|PL|dolnośląskie|50.7050|16.0000|border_crossing
KUD|Kudowa-Słone (granica)|Kudowa-Słone (border)|PL|dolnośląskie|50.4300|16.2300|border_crossing
KTW|Katowice|Katowice|PL|śląskie|50.2649|19.0238
CZE|Częstochowa|Częstochowa|PL|śląskie|50.8118|19.1203
PIO|Piotrków Trybunalski|Piotrków Trybunalski|PL|łódzkie|51.4052|19.7030
KRK|Kraków|Kraków|PL|małopolskie|50.0647|19.9450
KIE|Kielce|Kielce|PL|świętokrzyskie|50.8661|20.6286
RAD|Radom|Radom|PL|mazowieckie|51.4027|21.1471
RZE|Rzeszów|Rzeszów|PL|podkarpackie|50.0412|21.9991
LUB|Lublin|Lublin|PL|lubelskie|51.2465|22.5684
BIA|Białystok|Białystok|PL|podlaskie|53.1325|23.1688
BUD|Budzisko (granica)|Budzisko (border)|PL|podlaskie|54.2700|23.0800|border_crossing
GOR|Gorzyczki (granica)|Gorzyczki (border)|PL|śląskie|49.9500|18.3800|border_crossing
ZWA|Zwardoń (granica)|Zwardoń (border)|PL|śląskie|49.4980|18.9700|border_crossing
CHY|Chyżne (granica)|Chyżne (border)|PL|małopolskie|49.4300|19.6700|border_crossing
BAR|Barwinek (granica)|Barwinek (border)|PL|podkarpackie|49.4300|21.6900|border_crossing
BER|Berlin|Berlin|DE|Berlin|52.5200|13.4050
DRE|Drezno|Dresden|DE|Sachsen|51.0504|13.7373
LEJ|Lipsk|Leipzig|DE|Sachsen|51.3397|12.3731
NUE|Norymberga|Nuremberg|DE|Bayern|49.4521|11.0767
MUC|Monachium|Munich|DE|Bayern|48.1351|11.5820
FRA|Frankfurt nad Menem|Frankfurt am Main|DE|Hessen|50.1109|8.6821
CGN|Kolonia|Cologne|DE|Nordrhein-Westfalen|50.9375|6.9603
DTM|Dortmund|Dortmund|DE|Nordrhein-Westfalen|51.5136|7.4653
HAJ|Hanower|Hanover|DE|Niedersachsen|52.3759|9.7320
HAM|Hamburg|Hamburg|DE|Hamburg|53.5511|9.9937
BAD|Bad Bentheim (granica)|Bad Bentheim (border)|DE|Niedersachsen|52.3000|7.0800|border_crossing
VEN|Venlo (granica)|Venlo (border)|NL|Limburg|51.3700|6.2000|border_crossing
AAC|Akwizgran (granica)|Aachen (border)|DE|Nordrhein-Westfalen|50.7300|6.0300|border_crossing
FLE|Flensburg (granica)|Flensburg (border)|DE|Schleswig-Holstein|54.8000|9.3300|border_crossing
AMS|Amsterdam|Amsterdam|NL|Noord-Holland|52.3676|4.9041
RTM|Rotterdam|Rotterdam|NL|Zuid-Holland|51.9244|4.4777
HAZ|Hazeldonk (granica)|Hazeldonk (border)|NL|Noord-Brabant|51.4800|4.7400|border_crossing
ANR|Antwerpia|Antwerp|BE|Antwerpen|51.2194|4.4025
BRU|Bruksela|Brussels|BE|Bruxelles|50.8503|4.3517
REK|Rekkem (granica)|Rekkem (border)|BE|West-Vlaanderen|50.7900|3.1700|border_crossing
LIL|Lille|Lille|FR|Hauts-de-France|50.6292|3.0573
PAR|Paryż|Paris|FR|Île-de-France|48.8566|2.3522
LYO|Lyon|Lyon|FR|Auvergne-Rhône-Alpes|45.7640|4.8357
CAL|Calais|Calais|FR|Hauts-de-France|50.9513|1.8587
DVR|Dover (granica)|Dover (border)|GB|England|51.1279|1.3134|border_crossing
LON|Londyn|London|GB|England|51.5074|-0.1278
BHX|Birmingham|Birmingham|GB|England|52.4862|-1.8904
MAN|Manchester|Manchester|GB|England|53.4808|-2.2426
YST|Ystad|Ystad|SE|Skåne|55.4295|13.8200
MMA|Malmö|Malmö|SE|Skåne|55.6050|13.0038
GOT|Göteborg|Gothenburg|SE|Västra Götaland|57.7089|11.9746
STO|Sztokholm|Stockholm|SE|Stockholm|59.3293|18.0686
KAA|Karlskrona|Karlskrona|SE|Blekinge|56.1612|15.5869
CPH|Kopenhaga|Copenhagen|DK|Hovedstaden|55.6761|12.5683
ODE|Odense|Odense|DK|Syddanmark|55.4038|10.4024
HRK|Hradec Králové|Hradec Králové|CZ|Královéhradecký|50.2104|15.8252
PRG|Praga|Prague|CZ|Praha|50.0755|14.4378
OSR|Ostrawa|Ostrava|CZ|Moravskoslezský|49.8209|18.2625
BRQ|Brno|Brno|CZ|Jihomoravský|49.1951|16.6068
PET|Petrovice (granica)|Petrovice (border)|CZ|Ústecký|50.7900|13.9700|border_crossing
ROZ|Rozvadov (granica)|Rozvadov (border)|CZ|Plzeňský|49.6500|12.5300|border_crossing
MIK|Mikulov (granica)|Mikulov (border)|CZ|Jihomoravský|48.7800|16.6300|border_crossing
LAN|Lanžhot (granica)|Lanžhot (border)|CZ|Jihomoravský|48.7000|17.0000|border_crossing
BTS|Bratysława|Bratislava|SK|Bratislavský|48.1486|17.1077
ZIL|Żylina|Žilina|SK|Žilinský|49.2231|18.7394
KSC|Koszyce|Košice|SK|Košický|48.7164|21.2611
VIE|Wiedeń|Vienna|AT|Wien|48.2082|16.3738
VLL|Villach|Villach|AT|Kärnten|46.6100|13.8500
KUF|Kufstein (granica)|Kufstein (border)|AT|Tirol|47.5800|12.1700|border_crossing
BRN|Brenner (granica)|Brenner (border)|AT|Tirol|47.0000|11.5000|border_crossing
TAR|Tarvisio (granica)|Tarvisio (border)|IT|Friuli|46.5000|13.5800|border_crossing
VCE|Wenecja|Venice|IT|Veneto|45.4900|12.2400
VRN|Werona|Verona|IT|Veneto|45.4384|10.9916
MIL|Mediolan|Milan|IT|Lombardia|45.4642|9.1900
KUN|Kowno|Kaunas|LT|Kauno|54.8985|23.9036
VNO|Wilno|Vilnius|LT|Vilniaus|54.6872|25.2797
PAN|Poniewież|Panevėžys|LT|Panevėžio|55.7348|24.3575
GRE|Grenctāle (granica)|Grenctāle (border)|LV|Bauskas|56.2800|24.3000|border_crossing
RIX|Ryga|Riga|LV|Rīga|56.9496|24.1052
AIN|Ainaži (granica)|Ainaži (border)|LV|Limbažu|57.8700|24.3600|border_crossing
TLL|Tallinn|Tallinn|EE|Harju|59.4370|24.7536
"""

# from to km class country road [options]; class m motorway, e expressway, n national, f ferry
E = """
WAW STR 112 m PL A2
STR POZ 193 m PL A2 toll=0.17
POZ SWI 172 m PL A2 toll=0.17
SWI BER 98 m DE A12
LOD STR 25 e PL A1/DK14
STR TOR 145 m PL A1
TOR GDN 170 m PL A1 toll=0.12
WAW GDN 340 e PL S7
GDN GDY 35 e PL S6
GDN SZZ 345 e PL S6
POZ BYD 135 e PL S5
BYD TOR 48 n PL S10
BYD GDN 168 e PL S5/A1
POZ WRO 178 e PL S5
WRO KTW 195 m PL A4
KTW KRK 80 m PL A4 toll=0.30
KRK RZE 165 m PL A4
LOD PIO 50 m PL A1
PIO CZE 85 m PL A1
CZE KTW 75 m PL A1
WAW PIO 138 e PL S8
WAW RAD 105 e PL S7
RAD KIE 80 e PL S7
KIE KRK 115 e PL S7
RAD PIO 110 n PL DK12
RAD LUB 115 n PL DK12 max_weight=24
WAW LUB 172 e PL S17
LUB RZE 165 e PL S19
WAW BIA 195 e PL S8
BIA BUD 140 e PL S61
LOD WRO 222 e PL S8
LOD POZ 208 n PL DK92 toll=0
SZZ KOL 18 m PL A6
KOL BER 140 m DE A11
SZZ POZ 262 n PL DK10 toll=0
SZZ SWK 105 e PL S3
SZZ ZGA 215 e PL S3
ZGA LEG 100 e PL S3
ZGA SWI 92 n PL DK29
ZGA POZ 130 e PL S3/A2
LEG WRO 70 m PL A4
LEG ZGO 95 m PL A4
ZGO DRE 110 m DE A4
LEG LBW 75 e PL S3
LBW HRK 62 n CZ D11/I37
WRO KUD 132 n PL DK8 max_height=4.0
KUD HRK 55 n CZ I33
HRK PRG 115 m CZ D11
KTW GOR 72 m PL A1
GOR OSR 20 m CZ D1
OSR BRQ 170 m CZ D1
BRQ PRG 205 m CZ D1
KTW ZWA 105 e PL S1
ZWA ZIL 50 n SK I11
KRK CHY 92 n PL S7
CHY ZIL 102 n SK I59
RZE BAR 95 e PL S19
BAR KSC 112 n SK I21
KSC ZIL 255 m SK D1
ZIL BTS 200 m SK D1
DRE BER 193 m DE A13
DRE LEJ 115 m DE A14
LEJ BER 190 m DE A9
LEJ NUE 280 m DE A9
LEJ HAJ 260 m DE A14/A2
LEJ FRA 390 m DE A4/A5
NUE MUC 168 m DE A9
NUE FRA 225 m DE A3
FRA CGN 190 m DE A3
CGN DTM 95 m DE A1
CGN AAC 75 m DE A4
AAC BRU 140 m BE E40
BER HAJ 285 m DE A2
BER HAM 288 m DE A24
HAJ DTM 210 m DE A2
HAJ HAM 155 m DE A7
HAJ BAD 190 m DE A30
BAD AMS 175 m NL A1
DTM VEN 110 m DE A40
VEN RTM 165 m NL A67/A16
AMS RTM 78 m NL A4
RTM HAZ 55 m NL A16
HAZ ANR 45 m BE E19
ANR BRU 45 m BE E19
BRU REK 95 m BE E17
REK LIL 22 m FR A22
LIL PAR 225 m FR A1
LIL CAL 110 m FR A25/A16
PAR LYO 465 m FR A6
CAL DVR 45 f GB ferry fixed=160 minutes=150
DVR LON 125 m GB M20
LON BHX 190 m GB M40
BHX MAN 140 m GB M6
SWK YST 180 f SE ferry fixed=330 minutes=420
GDY KAA 290 f SE ferry fixed=420 minutes=660
YST MMA 60 e SE E65
KAA MMA 230 n SE E22
KAA STO 500 n SE E22
MMA GOT 275 m SE E6
GOT STO 470 e SE E4
MMA CPH 45 m DK E20 fixed=110
HAM FLE 160 m DE A7
FLE ODE 142 m DK E45/E20
ODE CPH 165 m DK E20 fixed=130
PRG PET 100 m CZ D8
PET DRE 50 m DE A17
PRG ROZ 165 m CZ D5
ROZ NUE 130 m DE A6
BRQ MIK 55 n CZ I52
MIK VIE 80 m AT A5
BRQ LAN 65 m CZ D2
LAN BTS 65 m SK D2
BTS VIE 80 m AT A6
VIE VLL 355 m AT A2
VLL TAR 30 m AT A2
TAR VCE 190 m IT A23/A4
VCE VRN 120 m IT A4
VRN MIL 160 m IT A4
MUC KUF 95 m DE A93
KUF BRN 110 m AT A13 toll=0.85
BRN VRN 230 m IT A22
BUD KUN 112 e LT A5
KUN VNO 102 m LT A1
KUN PAN 110 m LT A1/A2
PAN GRE 65 n LT A10
GRE RIX 90 n LV A7
RIX AIN 105 n LV A1
AIN TLL 193 n EE 4
"""

SITES = """
Baltic Hub Gdańsk|Baltic Hub Gdańsk|PL|pomorskie|port|54.3830|18.7060
Port Gdynia|Port of Gdynia|PL|pomorskie|port|54.5330|18.5300
Port Szczecin|Port of Szczecin|PL|zachodniopomorskie|port|53.4200|14.5900
Port Świnoujście|Port of Świnoujście|PL|zachodniopomorskie|port|53.9000|14.2700
Port Rotterdam Maasvlakte|Port of Rotterdam Maasvlakte|NL|Zuid-Holland|port|51.9500|4.0300
Port Hamburg|Port of Hamburg|DE|Hamburg|port|53.5200|9.9500
Terminal kolejowy Małaszewicze|Małaszewicze rail terminal|PL|lubelskie|rail_terminal|52.0200|23.5300
Euroterminal Sławków|Sławków Euroterminal|PL|śląskie|rail_terminal|50.2900|19.3600
Terminal kolejowy Poznań Franowo|Poznań Franowo rail terminal|PL|wielkopolskie|rail_terminal|52.3720|17.0050
Terminal kolejowy Łódź Olechów|Łódź Olechów rail terminal|PL|łódzkie|rail_terminal|51.7360|19.5570
Terminal kolejowy Duisburg|Duisburg rail terminal|DE|Nordrhein-Westfalen|rail_terminal|51.4000|6.7300
Centrum dystrybucyjne Błonie|Błonie distribution centre|PL|mazowieckie|distribution_centre|52.1950|20.6200
Centrum dystrybucyjne Stryków|Stryków distribution centre|PL|łódzkie|distribution_centre|51.9100|19.6200
Centrum dystrybucyjne Gądki|Gądki distribution centre|PL|wielkopolskie|distribution_centre|52.3100|17.0500
Centrum dystrybucyjne Bielany Wrocławskie|Bielany Wrocławskie distribution centre|PL|dolnośląskie|distribution_centre|51.0350|16.9600
Centrum dystrybucyjne Sosnowiec|Sosnowiec distribution centre|PL|śląskie|distribution_centre|50.2860|19.2100
Centrum dystrybucyjne Pruszcz Gdański|Pruszcz Gdański distribution centre|PL|pomorskie|distribution_centre|54.2600|18.6300
"""

SPEED = {"m": 78, "e": 74, "n": 57, "f": 30}
TOLL_EUR_KM = {
    "PL": 0.09,
    "DE": 0.34,
    "CZ": 0.24,
    "SK": 0.20,
    "AT": 0.44,
    "NL": 0.17,
    "BE": 0.20,
    "FR": 0.31,
    "GB": 0.03,
    "SE": 0.09,
    "DK": 0.16,
    "IT": 0.21,
    "LT": 0.10,
    "LV": 0.06,
    "EE": 0.05,
}
# Lowest Euro class assumed to be admitted to the city's low-emission zone.
LEZ = {"WAW": 5, "KRK": 6, "BER": 4, "MUC": 5, "AMS": 6, "RTM": 6, "ANR": 5, "BRU": 5, "PAR": 6, "LON": 6}


def build() -> dict:
    nodes = []
    for line in N.strip().splitlines():
        parts = line.split("|")
        code, pl, en, country, region, lat, lon = parts[:7]
        nodes.append(
            {
                "code": code,
                "name_pl": pl,
                "name_en": en,
                "country": country,
                "region": region,
                "kind": parts[7] if len(parts) > 7 else "city",
                "lat": float(lat),
                "lon": float(lon),
                "lez_min_euro": LEZ.get(code),
            }
        )
    codes = {n["code"] for n in nodes}
    edges = []
    for line in E.strip().splitlines():
        a, b, km, kind, country, road, *options = line.split()
        assert {a, b} <= codes, line
        opts = dict(o.split("=") for o in options)
        toll = float(opts.get("toll", TOLL_EUR_KM[country] if kind in "me" else 0))
        edges.append(
            {
                "from": a,
                "to": b,
                "km": float(km),
                "kind": kind,
                "country": country,
                "road": road,
                "speed_kmh": SPEED[kind],
                "toll_eur_km": toll,
                "fixed_eur": float(opts.get("fixed", 0)),
                "minutes": float(opts["minutes"]) if "minutes" in opts else None,
                "max_weight_t": float(opts["max_weight"]) if "max_weight" in opts else None,
                "max_height_m": float(opts["max_height"]) if "max_height" in opts else None,
            }
        )
    sites = [
        dict(
            zip(("name_pl", "name_en", "country", "region", "kind"), p[:5], strict=True),
            lat=float(p[5]),
            lon=float(p[6]),
        )
        for p in (s.split("|") for s in SITES.strip().splitlines())
    ]
    return {"about": __doc__.strip(), "nodes": nodes, "edges": edges, "sites": sites}


if __name__ == "__main__":
    path = Path(__file__).with_name("road_network.json")
    data = build()
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    print(len(data["nodes"]), "nodes,", len(data["edges"]), "edges,", len(data["sites"]), "sites")
