# Drošība

## Kur ir atslēgas

Bota marķieris (`TELEGRAM_BOT_TOKEN`) un Gemini atslēga (`GEMINI_API_KEY`) ir tikai failā
`.env`. Šis fails nav repozitorijā (`.gitignore`). Repozitorijā ir tikai `.env.example` bez
vērtībām. CI katrā pull request palaiž gitleaks, kas meklē noslēpumus kodā un vēsturē.

## Ja atslēga ir nopludināta (K1 R-06)

Bota marķieris:

1. Telegram atver @BotFather, `/revoke`, izvēlies botu. Vecais marķieris vairs nestrādā.
2. Ieraksti jauno marķieri failā `.env`.
3. Apturi un palaid botu no jauna.

Gemini atslēga:

1. Google AI Studio sadaļā API keys izdzēs veco atslēgu un izveido jaunu.
2. Ieraksti to failā `.env` un palaid botu no jauna.

Ja atslēga nonāca git vēsturē, ar nomaiņu pietiek: vēsture nav jātīra, jo vecā atslēga vairs
nederīga.

Datubāze klausās tikai uz `127.0.0.1:5433`, tāpēc no tīkla tai nevar piekļūt.

## Ja ir datu noplūde (K1 DR-10)

1. Apturi botu un nomaini visas atslēgas (augstāk).
2. Pieraksti: kas notika, kad, kuri dati un cik lietotāju skarti.
3. 72 stundu laikā paziņo Datu valsts inspekcijai (www.dvi.gov.lv).
4. Ja risks lietotājiem ir augsts, uzraksti viņiem ar bota ziņu: kas notika un ko darīt.
5. Izlabo cēloni, tad palaid botu no jauna.
