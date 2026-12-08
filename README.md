# Cik

Palaist datubāzi: `docker compose up -d db`
Palaist botu: `.venv\Scripts\python -m cik` (vispirms ieraksti bota marķieri failā `.env`)
Izmēģināt bez Telegram (lokālais testa režīms): `.venv\Scripts\python -m cik.console`
Palaist testus: `.venv\Scripts\python -m pytest`

Cik ir Telegram bots: viena ziņa, piemēram `kafija 3,50` vai `alga 1200`, ir viens ieraksts.

## Pirmo reizi

Vajag Python 3.12 vai jaunāku un Docker. Komandas ir PowerShell logam mapē `cik`.

```
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
copy .env.example .env
```

Failā `.env` ieraksti `TELEGRAM_BOT_TOKEN` (to dod @BotFather). Datubāze ir uz porta 5433,
lai netraucētu PostgreSQL, kas jau var būt datorā uz 5432. Bots pats palaiž migrācijas.
Kamēr bots strādā, `http://127.0.0.1:8000/health` rāda, vai datubāze atbild.

Konsolē raksti ziņas kā botam. Pogu nospied, uzrakstot `@` un pogas kodu, ko konsole
rāda aiz bultiņas, piemēram `@del:1`.

## Kas strādā

- `/start`: reģistrācija (atkārtots `/start` neko nedublē)
- ieraksts ar vienu ziņu: summa ar komatu vai punktu, `1 200` ar atstarpi, izdevums vai
  ienākums (`+30` vienmēr ir ienākums, `-30` ir izdevums), kategorija no vārdnīcas
  `src/cik/parser/keywords.toml` (lielie burti un garumzīmes nav svarīgi: `aptiekā` = `aptieka`)
- neskaidru summu (`1.200`, `3,505`, divi skaitļi) bots neuzmin, bet pajautā;
  bez summas parāda piemēru
- kategorijas: 26 izdevumu un 11 ienākumu (`src/cik/categories.py`); arī ienākumam ir
  kategorija
- nezināms vārds: ieraksts saglabājas kategorijā „Cits”, bots jautā kategoriju ar 5 tuvākajām
  (pēc burtu trijotņu līdzības ar kategoriju nosaukumiem un atslēgvārdiem, nedaudz priekšroka
  šogad biežāk lietotajām), „Cits” un „Vairāk…” (visas tā veida kategorijas, savējās pirmās)
- uz jautājumu var arī uzrakstīt kategoriju bez summas: bots atpazīst nosaukumu vai
  atslēgvārdu (`restorans` → Restorāni); ja tāda nav, izveido lietotāja paša kategoriju (līdz
  30 zīmēm, līdz 30 savām kategorijām). Ziņa ar summu ir jauns ieraksts. Atvērtais jautājums
  glabājas tikai atmiņā: pēc bota restartēšanas tas aizmirstas
- bots mācās no lietotāja izvēles (poga, „Vairāk…”, uzrakstīts nosaukums, `/labot`): ziņas
  vārdi (no 3 burtiem, bez cipariem) glabājas tabulā `user_keyword`, un nākamreiz tie paši vārdi
  saņem to pašu kategoriju bez jautājuma
- K1 R-01 (slēgts kategoriju saraksts, jaunas kategorijas nav) mainīts pēc lietotāja lēmuma:
  lietotāji var pievienot savas kategorijas
- valodas modelis (Google Gemini): ja `.env` ir `GEMINI_API_KEY` un lietotājs to atļāvis
  (`/start` vai `/modelis`), nezināma vārda kategoriju (arī ienākumam) uzmin modelis (līdz
  200 zīmēm, 5 s taimauts, 50 izsaukumi dienā). Modelis saņem atļauto sarakstu (tā veida
  iebūvētās kategorijas un lietotāja paša kategoriju nosaukumus); atbilde ārpus saraksta,
  kļūda vai „cits” nozīmē „Cits” un pogas. Modeļa atbildi bots neiegaumē. Bez atslēgas modelis
  ir izslēgts. Modelis strādā Gemini bezmaksas līmenī (15 pieprasījumi minūtē, 500 dienā
  projektam); pārsniedzot limitu, bots izmanto „Cits” un pogas. Tas atšķiras no K3 DR-08
  (apmaksātais līmenis). Modeļi ir rezerves secībā (`GEMINI_MODELS`): ja viens ir pārslogots,
  pārsniedz limitu vai vairs nav pieejams, bots mēģina nākamo. Visiem kopā ir tie paši 5 s.
- ja kategoriju neatrada vārdnīca, sākotnējais ziņas teksts glabājas tabulā `raw_message`
  (no tā bots mācās lietotāja izvēli; to dzēš kopā ar ierakstu)
- `/ieraksti`: pēdējie ieraksti ar numuriem
- `/kopsavilkums`: ienākumi, izdevumi, starpība, ienākumi un izdevumi pa kategorijām šajā mēnesī
  (Rīgas laikā); tukšs mēnesis un kļūda ar pogu „Mēģināt vēlreiz”
- `/labot <nr|last>`, `/labot 3 2,80`, dzēšana ar apstiprinājumu; katra izmaiņa
  saglabājas tabulā `entry_change`
- `/limits 600` un `/limits off`: brīdinājums pie 80 % un pārsniegumā, katrs vienreiz mēnesī
- `/eksports`: visi ieraksti parastā CSV failā (UTF-8 ar BOM, lai Excel parāda garumzīmes;
  atdalītājs `,`, summā punkts); kategorija abiem veidiem, avots ienākumiem
- `/dzest_visu`: bots paskaidro, kas tiks dzēsts, un gaida vārdu `DZĒST` (der arī `dzest`);
  jebkura cita atbilde atceļ. Vienā transakcijā dzēš lietotāju un visus viņa datus; pēc tam
  jāsāk ar `/start`
- `/mani_dati`: kas par lietotāju glabājas (cik ierakstu, izmaiņu, ziņu tekstu, savu
  kategoriju, iemācītu vārdu, limits, Gemini atļauja) un cik ilgi (K1 DR-03)
- `/help`
- atbilde, kas garāka par 4096 zīmēm (Telegram robeža), tiek saīsināta ar norādi, cik rindu
  nav parādīts (K1 NFR-08)
- plānotie uzdevumi (Rīgas laikā, kamēr bots strādā): katru nakti 03:00 dzēš ierakstus un
  to izmaiņas, kas vecākas par 24 mēnešiem, ziņu tekstus pēc 30 dienām un apstrādātos
  atjauninājumus pēc 7 dienām; pirmdienās 09:00 nedēļas kopsavilkums (ienākumi, izdevumi,
  starpība, 3 lielākās ienākumu un 3 lielākās izdevumu kategorijas) tiem, kam iepriekšējā nedēļā bija ieraksti
- svešu ierakstu nevar ne redzēt, ne labot (atbilde: ieraksts nav atrasts); atkārtota ziņa
  vai atjauninājums neveido otru ierakstu

## Kas izgriezts (nav šajā versijā)

Salīdzinājumā ar K1 un K3 šī ir mazākā versija, kas strādā uz viena datora:

- PIN, sesija, bloķēšana un atjaunošanas kods (K1 5.3., NFR-06), tātad arī dzēšana pēc 24 h
  bez PIN
- izvietošana serverī (Hetzner, Caddy, HTTPS, webhook ar `secret_token`, K1 NFR-05). Bots
  strādā ar long polling, tāpēc HTTPS un webhook nav vajadzīgi
- dublējumi (`pg_dump`, K1 R-04) un ārēja `/health` uzraudzība (K1 NFR-10)
- APScheduler: plānotie uzdevumi glabājas tikai atmiņā. Ja bots 03:00 nestrādā, dzēšana notiek
  nākamajā naktī, un nokavētais nedēļas kopsavilkums netiek sūtīts
- maksāšanas veids (FR-09)
- atsevišķas datubāzes lomas (K3: `entry_change` tikai INSERT un SELECT); lietotne izmanto
  vienu lomu
- import-linter moduļu robežām (K3 lēmums 1)
- Telegram izsaukuma atkārtošana 3 reizes (K3); neizdevusies atbilde tiek ierakstīta žurnālā
- NFR-01 (2 s uz servera) un NFR-04 (200 ziņu marķēta kopa) mērījumi; ir tikai testi
  kopsavilkumam (1000 ieraksti zem 1 s) un 200 ierakstu kontroles kopa
- Gemini apmaksātais līmenis (K1 DR-08): tiek izmantots bezmaksas līmenis, skat. augstāk

Drošība un atslēgu nomaiņa: [SECURITY.md](SECURITY.md).
