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
  ienākums, kategorija no vārdnīcas `src/cik/parser/keywords.toml`
- neskaidru summu (`1.200`, `3,505`, divi skaitļi) bots neuzmin, bet pajautā;
  bez summas parāda piemēru
- nezināms vārds: ieraksts saglabājas kategorijā „Cits”, bots jautā kategoriju ar pogām
- valodas modelis (Google Gemini): ja `.env` ir `GEMINI_API_KEY` un lietotājs to atļāvis
  (`/start` vai `/modelis`), nezināma vārda kategoriju uzmin modelis (līdz 200 zīmēm, 5 s
  taimauts, 50 izsaukumi dienā); kļūdas gadījumā ir „Cits” un pogas. Bez atslēgas modelis
  ir izslēgts. Modelis strādā Gemini bezmaksas līmenī (15 pieprasījumi minūtē, 500 dienā
  projektam); pārsniedzot limitu, bots izmanto „Cits” un pogas. Tas atšķiras no K3 DR-08
  (apmaksātais līmenis). Modeļi ir rezerves secībā (`GEMINI_MODELS`): ja viens ir pārslogots,
  pārsniedz limitu vai vairs nav pieejams, bots mēģina nākamo. Visiem kopā ir tie paši 5 s.
- ja kategoriju neatrada parsētājs, sākotnējais ziņas teksts glabājas tabulā `raw_message`
  (to dzēš kopā ar ierakstu)
- `/ieraksti`: pēdējie ieraksti ar numuriem
- `/kopsavilkums`: ienākumi, izdevumi, starpība un izdevumi pa kategorijām šajā mēnesī
  (Rīgas laikā); tukšs mēnesis un kļūda ar pogu „Mēģināt vēlreiz”
- `/labot <nr|last>`, `/labot 3 2,80`, dzēšana ar apstiprinājumu; katra izmaiņa
  saglabājas tabulā `entry_change`
- `/limits 600` un `/limits off`: brīdinājums pie 80 % un pārsniegumā, katrs vienreiz mēnesī
- `/eksports`: visi ieraksti CSV failā (UTF-8 ar BOM, atdalītājs `;`, decimālkomats, lai
  latviskais Excel parāda garumzīmes un summas)
- `/dzest_visu`: bots paskaidro, kas tiks dzēsts, un gaida vārdu `DZĒST` (der arī `dzest`);
  jebkura cita atbilde atceļ. Vienā transakcijā dzēš lietotāju un visus viņa datus; pēc tam
  jāsāk ar `/start`
- `/help`
- plānotie uzdevumi (Rīgas laikā, kamēr bots strādā): katru nakti 03:00 dzēš ierakstus un
  to izmaiņas, kas vecākas par 24 mēnešiem, ziņu tekstus pēc 30 dienām un apstrādātos
  atjauninājumus pēc 7 dienām; pirmdienās 09:00 nedēļas kopsavilkums (ienākumi, izdevumi,
  starpība, 3 lielākās kategorijas) tiem, kam iepriekšējā nedēļā bija ieraksti
- svešu ierakstu nevar ne redzēt, ne labot (atbilde: ieraksts nav atrasts); atkārtota ziņa
  vai atjauninājums neveido otru ierakstu

## Kas izgriezts (nav šajā versijā)

PIN (un tātad arī dzēšana pēc 24 h bez PIN), APScheduler (plānotie uzdevumi glabājas tikai
atmiņā: ja bots 03:00 nestrādā, dzēšana notiek nākamajā naktī, un nokavētais nedēļas
kopsavilkums netiek sūtīts), dublējumi, Caddy un webhook. Bots strādā ar long polling, tāpēc HTTPS nav vajadzīgs. Maksāšanas veids (FR-09)
arī nav ieviests.
