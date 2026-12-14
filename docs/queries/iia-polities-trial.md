# Trial R55: which area, which polygon? Six IIA 1938-39 records

Question asked of each record: what area did this printed name cover at that date, and which polygon stands for it. The general design is in [../queries.md](../queries.md); this file is the worked example.

Trial by a research agent, 2026-11-13. Nothing in the library was changed. "pdf N" means a page I looked at in the scan but that no element holds: those statements are **not extracted, not traced**.

## What the library had

| source | state | what helped |
|---|---|---|
| iia-1938-39 | extracted: crop tables 73-113 (pdf 302-417), t45 p236, contents | row labels, footnotes, keys beside figures |
| iia-1938-39, not extracted | Table 1 *Superficie territoriale et population* (pdf 40-57), Introduction (pdf 9-37), end notes by country (pdf 1051-1058) | **almost every definition of coverage is here**: `*` "Frontières de 1937", territory footnotes, areas in km², the notes per country |
| iia-1909-21, 1925-26, 1929-30, 1932-33, 1933-34, 1939-45 | sources only, nothing extracted | none |
| fao-crops-1949 | extracted crop tables | "Germany 1) Includes Saar" with a separate Saar row (p21, fn p23 r002); "Prewar data have not been adjusted for territorial changes" (p77/head r008); intro (not extracted, pdf 15) "Germany (1937 area)" |
| tabgencom-fr-1928-p1 | French trade, text layer | other groupings of the same names: "Togo et Cameroun (Mandats français)" (pdf 13), "Afrique équatoriale et Afrique occidentale françaises" (pdf 27, 39), "Pologne (y compris Dantzig)", "Lituanie (y compris le territoire de Memel)" (pdf 39) |
| mulhall-dictionary-1899/1903 | extracted | "Germany" = German Empire of 1871; no coverage notes for these places |
| indisch-verslag-1940 | extracted | not relevant to these six |
| hertslet-africa-1896-v1, v3 | maps: v1 pdf 61 (General map of Africa, **1895**, 21 polygons), v3 pdf 53 (Congo agreement map, **1894**) | wrong date for 1938: German Kamerun of 1895 is not the French mandate of 1922. Useful only for 1890s records |
| outside | CShapes 2.0 (ETH Zürich, states **and dependencies** 1886-2019, daily dates, CC BY-NC-SA 4.0, 26 MB GeoJSON) | matched five of six; kept in the scratchpad only (licence is non-commercial: not put in `library/geo/`) |

Check that worked every time: **the book's own area (Table 1, km²) against the polygon's area**. Within 0.1 % = same territory; a few % = same unit, other survey or periphery; more = wrong unit.

## 1. ALLEMAGNE 1) — Germany without Austria and Sudetenland, with the Saar

- **Record**: Table 76 Avoine (oats), printed p. 274, `iia-1938-39/p312/crops/r004` "Allemagne 1)", area 1938 = 2.697 (1,000 ha, c07); production 1938 = 63.658 (1,000 q, `p313/crops/r004/c04`). Footnote `p312/footnotes/r003`: "1) Y compris la Sarre; dans la moyenne on a adopté une évaluation pour ce territoire."
- **From the book**: "Autriche" is its own row (`p312/crops/r005`), so Allemagne is the *Ancien territoire* (contents: Table 3 "Allemagne: I. — Ancien territoire", Table 4 "II. — Autriche"). End note *Allemagne (y compris l'Autriche)*, pdf 1051 (printed 1013): Austria kept separate despite the March 1938 Anschluss; **the Sudetenland is not added to Germany: in all tables except trade its data stay in Czechoslovakia**. Table 1 (pdf 40): `Allemagne *`, "* Frontières de 1937", 470.715 km²; fn 2) "Depuis le 13 mars 1938, l'Autriche fait partie de l'Allemagne". The 1928-32 average holds an estimate for the Saar, which returned in March 1935.
- **Trap in the same book**: the trade tables use other borders. Introduction, pdf 18 (printed XX): Germany 1938 from 1 April leaves out trade with Austria; from October 1938 it includes the Sudeten regions' foreign trade. Same name, other area, depending on the kind of table.
- **Other books**: FAO 1949 "Germany 1) Includes Saar", with the Saar as its own row after the war (p21 r010, r012); its intro uses "Germany (1937 area)". Mulhall 1899 "Germany" is the 1871 Empire (with Alsace-Lorraine and Posen): another area.
- **Polygon**: CShapes 2.0 `Germany (Prussia)` gwcode 255, valid 1920-02-09 → 1938-09-28, 470,833 km² (book: 470,715, diff. 0.03 %). Holds Saarbrücken; not Opava (Sudetenland). For every year of the table, this one polygon.
- **Confidence**: high (book definition + matching area).
- **Uncertain**: Memel (annexed March 1939) is outside it, as it should be. Whether every crop series really kept the Saar for 1933-34 (before its return) beyond the footnote's word is not checked.

## 2. TCHÉCOSLOVAQUIE — the Republic before Munich, even for the 1938 harvest

- **Record**: Table 76 Avoine, printed p. 274, `iia-1938-39/p312/crops/r028` "Tchécoslovaquie", area 1938 = 770 (c07); production 1938 = 13.905 (`p313/crops/r028/c04`). No footnote mark.
- **From the book**: end note *Tchécoslovaquie*, pdf 1052 (printed 1014): "Toutes les données publiées dans cet Annuaire, sauf celles des tableaux du commerce international, se rapportent aux territoires de l'ancienne République tchécoslovaque." The notes *Hongrie* and *Pologne* on the same page say the territories they took in Oct.-Nov. 1938 (southern Slovakia, Teschen/Zaolzie) are **not** added to them. Table 1: `Tchécoslovaquie *`, 1937 frontiers, 140.508 km²; also `Pologne *` 388.634, `Hongrie *` 93.086.
- **Polygon**: CShapes 2.0 `Czechoslovakia` 315, valid 1918-11-10 → 1938-09-28, 140,397 km² (diff. 0.08 %). Not the later features (116,616 from 1938-09-29; 100,821 from 1938-11-01), even though the harvest is 1938. Poland: `Poland` 290, 1921-03-17 → 1945-05-06, 388,378 km² (0.07 %), holds Lviv: interwar Poland, not today's.
- **Confidence**: high.
- **Uncertain**: whether all 1938 figures were really gathered on the old territory (Prague sent them for a harvest partly taken after Munich) — the book says so; not checked elsewhere.

## 3. AFRIQUE OCCIDENTALE FRANÇAISE — a federation of colonies, whose parts changed

- **Record**: Table 79 Maïs, printed p. 282, `iia-1938-39/p320/crops/r021` "Afrique occidentale franç.", area 1936 = 720 (c05; 1937-38 "..."); production 1936 = 5.545 (`p321/crops/r021/c02`). Key 1) on the 1928-32 figure ("Chiffre calculé"). Sub-rows in brackets r022-r029: Côte d'Ivoire 5), Dahomey, Guinée française, **Haute-Volta 5)** (figures for 1928-32 only, then "-"), Mauritanie, Niger 5), Sénégal, Soudan français 5). Footnote 5) `p320/footnotes/r007`: from 1933 Haute-Volta was divided between Côte d'Ivoire, Niger and Soudan français, whose figures include the part attached.
- **From the book**: Table 1, pdf 50: AOF 4.701.575 km² with 8 parts a)-h), incl. **c) Dakar et dépendances** (175 km²), no Haute-Volta. End note *Afrique occidentale française*, pdf 1056 (printed 1018): the decree of **5 September 1932**, and a table splitting Haute-Volta's area, population, crops and livestock between the three colonies.
- **Other books**: the French trade tables of 1928 group AOF with AEF ("Afrique équatoriale et Afrique occidentale françaises", tabgencom pdf 27, 39): a trade figure there is a larger area.
- **Polygon**: no AOF feature in CShapes; build the union of the colonies valid at the date: Senegal 433, Mauritania 435, Guinea 438, Benin 434, Mali 432 (1932-09-04 → 1944-07-03), Niger 436 (1932-09-04 → 1947-01-02), Cote D'Ivoire 437 (1933-08-09 → 1947-01-02, holds Ouagadougou and Bobo-Dioulasso). Sum 4,623,721 km² (book 4,701,575, −1.7 %). For a 1928-32 figure use the pre-1932 features plus Burkina Faso (Upper Volta) 439. Dakar is inside Senegal's polygon.
- **Confidence**: high for the union; medium for the exact edges (CShapes dates the split 1932-09-04, the book's crop footnote says "à partir de 1933").
- **Uncertain**: the 1.7 % area gap (Saharan edges of Mauritania/Niger/Soudan were loosely defined). The sub-rows of 1933-38 are not the colonies of 1928-32: a series per colony breaks in 1933.

## 4. CAMEROUN (MAND. FRANÇ.) — the French mandate, not the country of today

- **Record**: Table 79 Maïs, printed p. 282, `iia-1938-39/p320/crops/r034` "Cameroun (mand. franç.)", area 1937 = 60 (c06); production 1937 = 360 (`p321/crops/r034/c03`). The row above, `r033` "**) Cameroun (mand. brit.)", is a separate territory, left out of the totals (`**)`).
- **From the book**: Table 1, pdf 50: "Cameroun (territoire sous mandat)" 419.028 km², under the French possessions; "Cameroun (terr. sous mandat)" under Nigeria in the British list (pdf 52).
- **Other books**: tabgencom 1928 groups "Togo et Cameroun (Mandats français)" (pdf 13): a trade figure there is two territories. FAO 1949 "French Cameroons" separate from "British Cameroons"; one FAO table says "Includes British Cameroons" (p63/footnotes r015). Hertslet 1895 "Kamerun (German)" (v1 map p061) is the pre-1919 colony: other borders.
- **Polygon**: CShapes 2.0 `Cameroon` 471, valid 1922-07-19 → 1959-12-30, 423,069 km² (book 419,028, +1.0 %). Today's Cameroon = this + the southern British Cameroons (1961); the northern part went to Nigeria.
- **Confidence**: high.
- **Uncertain**: the 1 % gap (survey).

## 5. INDE — British India without Burma, minus some edges

- **Record**: Table 73 Froment (wheat), printed p. 266, `iia-1938-39/p304/crops/r009` "Inde", area 1938 = 14.414 (c07); production 1938 = 109.672 (`p305/crops/r010/c04`). Burma is its own row (`p304/crops/r003`). Key 1) "Voir notes à la fin du volume" is on the page (`p304/footnotes/r006`).
- **From the book**: end note *Inde et Birmanie*, pdf 1055 (printed 1017): Burma separated on 1 April 1937 and separated **for all years** printed. Wheat, cotton, jute, tea and coffee cover "pour ainsi dire toute l'Inde, à l'exception de quelques zones périphériques du Béloutchistan, du Cachemire, du Népal et du Sikkim"; for other crops only British provinces, plus some princely states (Bombay states, Hyderabad, Mysore, Rajputana, Baroda, …). So the area depends on the crop. Table 1, pdf 46: Inde 4.071.311 km² = a) Provinces britanniques (Birmanie excl.) 2.225.950 + b) États indigènes 1.845.361; fn 3) Burma separated 1 April 1937. Other tables print "Inde: Provinces britanniques" and "**) Indian States" as separate rows (`p310/crops/r008`, `p319/crops/r049`) and footnote 10) "Non compris la Birmanie".
- **Other books**: FAO 1949 prints India and Pakistan apart, sometimes "Pakistan included under India" (p65/footnotes r002) or "India & Pakistan" (p47 r019); its prewar data "not adjusted for territorial changes" (p77/head r008). So an FAO 1949 "India" prewar figure may be the IIA's whole India; an FAO post-1947 figure is not.
- **Polygon**: CShapes 2.0 `India` 750, valid 1937-03-31 → 1947-08-13, 4,227,510 km² (book 4,071,311, +3.8 %); holds Quetta and Srinagar. For the wheat row: that polygon less the uncovered edges of Baluchistan and Kashmir, which no dataset draws; better kept as "India 1937-47, coverage incomplete at the edges". Rows "Provinces britanniques" need the provinces (no open 1937 dataset found; build from GADM districts by the 1931 census list).
- **Confidence**: medium (the unit is right; its covered part is not drawable).
- **Uncertain**: what exactly "zones périphériques" means; whether the 3.8 % gap is those edges, Aden (separated 1937), or the tribal areas.

## 6. KOUANG-TOUNG / KWANTUNG — a Japanese leased territory, not Guangdong

- **Record**: Table 79 Maïs, printed p. 282, `iia-1938-39/p320/crops/r009` "Kouang-Toung", area 1936 = 98 (c05); English page `p321/crops/r009` "Kwantung", production 1936 = 1.321 (c02), yield 13,5. Under ASIE, between Japon and Mandchoukouo.
- **The trap**: read today, the name looks like Guangdong (Canton province, 廣東). It is 關東, Kwantung: the tip of the Liaodong peninsula (Port Arthur, Dairen/Dalian). The same book also lists **Kouang-Tchéou-Wan**, a French lease that *is* in Guangdong (Table 1, pdf 46, no. 112, 842 km²).
- **From the book**: Table 1, pdf 48: under "Colonies etc., japonaises", no. 136 "Kouang-Toung 3)" 3.792 km²; fn 3) "Y compris la zone du chemin de fer de la Mandchourie du sud". The English label "Kwantung" settles the spelling.
- **Outside**: Wikipedia, *Kwantung Leased Territory* (fetched): Japanese 1905-1945, about 3,500 km², from the north shore of Yadang Bay to Pikou; the railway zone was separate and passed to Manchukuo.
- **Polygon**: none drawn anywhere I found. CShapes 2.0 has no feature; the lease lies inside `China` 710 (Dalian point inside). Build: GADM (CHN level 3) districts of today's Dalian south of the 1898 line Yadang Bay–Pikou (Lüshunkou, Xigang, Zhongshan, Shahekou, Ganjingzi, Jinzhou, part of Pulandian), and check the sum against ~3,500 km².
- **Confidence**: high on what it is; low on the polygon (to build; edges approximate).
- **Uncertain**: whether the crop figures, like Table 1's area (3,792 km²), include the railway zone, which ran far north to Changchun: the book does not say.

## Also seen (not worked out)

- `Afr. orient. ital.: Erythrée` with key 6) "Y compris le Tigrai" beside the 1936 figures (`p320/crops/r030`, `p320/footnotes/r008`): from 1936 "Eritrea" is the Italian governorate with Tigray; CShapes `Eritrea` 531 does not hold Mekele (it stays in `Ethiopia`).
- Table 1 (not extracted): Côte de l'Or "Y compris Ashanti et Territoires septentrionaux", with British Togoland listed beneath; Union sud-africaine incl. Walvis Bay; Sud-Ouest africain incl. Caprivi Zipfel; Maroc français incl. an estimate for "territoire non occupé"; Rio de Oro incl. Ifni; Malaisie: Établissements du Détroit incl. Labuan, Christmas and Cocos.

## What was missing (for the general list see ../queries.md)

1. Table 1, the Introduction and the end notes are not extracted: every answer above rests on pages I read off the scan, untraced.
2. Footnote keys on figures are set aside per reading but not linked to a row's coverage: "6) Y compris le Tigrai" applies from 1936 only, and nothing records that.
3. No gazetteer: printed name → unit → area at a date → polygon id. Each answer rebuilt it by hand.
4. No geodata in the library; CShapes is non-commercial, so it was used from the scratchpad, not kept.
5. Other IIA years are not extracted, so "how did 1932-33 define AOF?" cannot be asked yet.

Cost: 2 page fetches (CShapes page, Wikipedia), 4 HEAD requests and 2 downloads (CShapes GeoJSON 26 MB, codebook 120 KB); ~45 scan pages rendered and looked at or OCR'd locally (RapidOCR, CPU); no model reading.
