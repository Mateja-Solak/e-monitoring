# Ručno testiranje aplikacije na GNS3 labu

Ovo je kontrolna lista za ručnu provjeru cijele aplikacije na GNS3 labu, od dodavanja uređaja do failovera i obavijesti. Kolonu *Rezultat* popuniti tokom testa (✅ / ❌ + napomena).

- Postavljanje laba: `docs/gns3_lab.md`
- Detalji failover scenarija i ranija mjerenja: `docs/failover_test.md`

Komande označene s **R1/R2/R3** kucaju se u konzoli rutera u GNS3. Komande za **PC1/PC2** idu u VPCS konzolu, a sve ostale u Windows terminal.

---

## 0. Priprema

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 0.1 | Pokrenuti GNS3, GNS3 VM i sve uređaje u projektu `lab/e-monitoring-lab.gns3` (rutere jedan po jedan) | svi čvorovi zeleni | |
| 0.2 | Iz terminala: `ping 192.168.245.11`, `.12`, `.13` | sva tri odgovaraju | |
| 0.3 | `ssh admin@192.168.245.11` | prijava radi (za grešku `Unable to negotiate` vidi *SSH s Windows 11* u `gns3_lab.md`) | |
| 0.4 | `ssh -p 830 admin@192.168.245.11 -s netconf` | dobija se XML `<hello>` | |
| 0.5 | PC1: `ping 172.16.2.10` | ping prolazi | |
| 0.6 | R1: `show ip route static` | samo `172.16.2.0/24 via 10.0.12.2` (ako je ostala ruta via `10.0.13.2` od ranijeg testa, ukloniti je) | |
| 0.7 | R1 i R2: `show lldp neighbors` | R1 vidi R2 i R3 | |

Za test od nule koristiti praznu bazu. Ili obrisati/preimenovati `%LOCALAPPDATA%\E-Monitoring\emonitoring.db`, ili pokrenuti sa zasebnom bazom:

```powershell
venv\Scripts\activate
$env:EMON_DB_PATH = "$env:TEMP\emon_test.db"
python main.py
```

---

## 1. Osnovni prozor (FE01)

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 1.1 | Pokrenuti `python main.py` | maksimizovan prozor *E-Monitoring* (tamna tema) s panelima *Uređaji* i *Graf*, a ispod njih *Detalji i log* (tabovi *Detalji uređaja*, *Događaji* i *Poruke*) | |
| 1.2 | Zaglavlje (desno) | `Uređaji: 0`, `Polling: zaustavljen` | |
| 1.3 | Meniji | *Fajl → Postavke obavijesti..., Izlaz*; *Prikaz → Failover parovi...*; *Pomoć → O aplikaciji...* | |

---

## 2. Dodavanje uređaja i test konekcije (FE02, BE06, FE03)

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 2.1 | *Dodaj* | traži se master lozinka; unijeti je i **zapamtiti** (koristi se za sve kredencijale) | |
| 2.2 | Naziv `R1`, IP `192.168.245.11`, protokol **NETCONF** | port se sam postavi na 830 | |
| 2.3 | Promijeniti protokol na SSH, pa na RESTCONF, pa nazad na NETCONF | port prati izbor: 22 / 443 / 830 | |
| 2.4 | Unijeti korisničko ime i lozinku, *Detekcija: automatska*, pa *Testiraj konekciju* | konekcija uspješna, Vendor `Cisco`. NETCONF capabilities ne sadrže model, pa se otvara *Ručni izbor proizvođača i modela*: izabrati Cisco / CSR1000V (sa SSH protokolom model se prepozna iz `show version`) | |
| 2.5 | *Sačuvaj* | R1 se pojavi u listi, `Uređaji: 1` | |
| 2.6 | Isto ponoviti za **R2** (`.12`) i **R3** (`.13`), NETCONF | tri uređaja u listi | |
| 2.7 | **Negativno:** *Dodaj*, IP `999.1.1.1`, *Sačuvaj* | upozorenje *Nevažeći unos* | |
| 2.8 | **Negativno:** pogrešna lozinka za R1, *Testiraj konekciju* | jasna poruka o grešci, aplikacija se ne ruši | |
| 2.9 | **Negativno:** nepostojeća adresa (npr. `192.168.245.99`) | greška/timeout nakon ~10 s, bez rušenja | |
| 2.10 | **Ručna detekcija (FE03):** u dijalogu izabrati *Ručna* | otvara se izbor proizvođača i modela; izbor Cisco / CSR1000V se prihvata (učitava se YANG model) | |
| 2.11 | *Izmijeni* na R3, promijeniti naziv, sačuvati (lozinka može ostati prazna) | korisničko ime je popunjeno; lista prikazuje novi naziv, kredencijali ostaju | |
| 2.12 | *Obriši* na R3, potvrditi, pa ga ponovo dodati | R3 nestane, zatim se vrati | |
| 2.13 | Zatvoriti i ponovo pokrenuti aplikaciju | uređaji su i dalje tu; pri prvoj akciji opet se traži master lozinka | |
| 2.14 | **Negativno:** pogrešna master lozinka nakon restarta | dijalog ponovo traži lozinku (*Pogrešna master lozinka. Pokušajte ponovo*); pogrešna lozinka se ne pamti | |

---

## 3. Lista uređaja, detalji interfejsa i polling (FE04, BE10/BE13)

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 3.1 | Kliknuti R1 u listi | `Polling: aktivan`; status R1 postaje dostupan | |
| 3.2 | Tab *Detalji uređaja* (otvori se sam pri izboru uređaja) | tabela (Naziv, Status, Brzina, IP adresa, Saobraćaj) s Gi1–Gi4, sve `up`, IP adrese iz adresnog plana | |
| 3.3 | PC1: `ping 172.16.2.10 -t`, posmatrati 15–20 s | kolona *Saobraćaj* za Gi2 i Gi4 na R1 raste, bez ručnog osvježavanja (polling svakih 5 s) | |
| 3.4 | R3: `interface Gi1` → `shutdown` (gasi management) | nakon jednog-dva polla R3 postaje nedostupan u listi; tab *Poruke*: `Uređaj ... nedostupan: ...` | |
| 3.5 | R3: `no shutdown` na Gi1 | R3 ponovo dostupan | |

---

## 4. Otkrivanje topologije i graf (FE05, FE06, BE07–BE09)

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 4.1 | Izabrati R1, u panelu *Graf* kliknuti *Ponovo otkrij topologiju* (traje ~10 s, prozor za to vrijeme ne reaguje) | tri čvora R1, R2, R3 i tri linka (R1 Gi2–R2 Gi2, R1 Gi3–R3 Gi2, R2 Gi3–R3 Gi3); **nema** novih uređaja `R*.lab.local` ni linkova na Gi1 | |
| 4.2 | Linkovi | zeleni (oba kraja `up`) | |
| 4.3 | Klik na čvor R2 u grafu | R2 se izabere u listi uređaja i prikažu se njegovi detalji | |
| 4.4 | Točkić miša / prevlačenje | zoom i pomjeranje rade | |
| 4.5 | Ponoviti otkrivanje | nema duplih uređaja ni linkova | |
| 4.5a | Prazna baza, dodati **samo R1**, pa otkriti topologiju | pojave se `R2.lab.local (192.168.245.12)` i `R3.lab.local (192.168.245.13)` sa statusom *Neupravljan (nema kredencijala)*; nema poruka *nedostupan*; nakon *Izmijeni* i unosa kredencijala postaju dostupni | |
| 4.6 | R1 **i** R2: `interface Gi2` → `shutdown` (bez failover parova) | link R1–R2 postaje **crven** u roku od ~5–10 s | |
| 4.7 | R1 i R2: `no shutdown` na Gi2 | link ponovo zelen | |

---

## 5. Failover parovi (FE07, FE08)

*Prikaz → Failover parovi... → Dodaj*:

| Uređaj | Primarni | Sekundarni | Failback režim | Hold-down | Odredišna mreža | Next-hop |
|---|---|---|---|---|---|---|
| R1 | GigabitEthernet2 | GigabitEthernet3 | automatski | 30 s | `172.16.2.0/24` | `10.0.13.2` |
| R2 | GigabitEthernet2 | GigabitEthernet3 | automatski | 30 s | `172.16.1.0/24` | `10.0.23.2` |

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 5.1 | Dodati oba para | oba u tabeli, stanje `normal` | |
| 5.2 | **Negativno:** isti interfejs kao primarni i sekundarni | upozorenje, par se ne snima | |
| 5.3 | **Negativno:** neispravna mreža (`172.16.2.0/99`) ili next-hop (`abc`) | upozorenje, par se ne snima | |
| 5.4 | *Izmijeni* par, promijeniti hold-down, sačuvati | izmjena vidljiva u tabeli | |
| 5.5 | Izabrati par u stanju `normal` | *Vrati na primarni* je onemogućeno (aktivno je samo u stanju `recovering`) | |

---

## 6. Failover i automatski failback (BE14–BE16, FE06, FE09, FE10)

Ostaviti otvoren prozor *Failover parovi* (osvježava se svake 3 s) i tab *Detalji i log → Događaji*.

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 6.1 | PC1: `ping 172.16.2.10 -t` | ping prolazi | |
| 6.2 | Zapisati vrijeme, pa R1 **i** R2: `interface Gi2` → `shutdown` | ping pada; link R1–R2 crven | |
| 6.3 | Čekati ~25–35 s (3 provjere; jedan polling ciklus za 3 uređaja traje ~9–12 s) | **Događaji:** `link_down` pa `failover` za oba para; **obavijest:** traka iznad panela i Windows notifikacija (*Pad primarnog linka*, *Failover na sekundarni link*); stanje para `failed_over`; ping ponovo prolazi; sekundarni put na grafu **narandžast** | |
| 6.4 | R1: `show ip route 172.16.2.0`, R2: `show ip route 172.16.1.0` | ruta via `10.0.13.2` / `10.0.23.2` | |
| 6.5 | PC1: `trace 172.16.2.10` | put ide preko R3 (`10.0.13.2`) | |
| 6.6 | R1 i R2: `no shutdown` na Gi2 | nakon ~30–40 s `link_up`, stanje `recovering`, obavijest *Primarni link oporavljen* | |
| 6.7 | Čekati hold-down (30 s) | `failback`, stanje `normal`, obavijest *Failback na primarni link*; ping prolazi cijelo vrijeme | |
| 6.8 | R1: `show running-config \| include ip route` | **samo** `ip route 172.16.2.0 255.255.255.0 10.0.12.2`; primarna ruta nije obrisana | |
| 6.9 | Isto na R2 | samo `ip route 172.16.1.0 255.255.255.0 10.0.12.1` | |
| 6.10 | Graf | svi linkovi zeleni | |

---

## 7. Ručni failback (BE16, FE08)

Oba para prebaciti na **ručni** failback (*Izmijeni*).

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 7.1 | Ponoviti korake 6.1–6.6 | failover radi, nakon oporavka stanje `recovering` | |
| 7.2 | Čekati duže od 1 min | stanje ostaje `recovering`, ruta via R3 ostaje (provjeriti `show ip route`) | |
| 7.3 | Izabrati par R1, *Vrati na primarni*, potvrditi | `failback` u logu, stanje `normal`, ruta via `10.0.12.2` | |
| 7.4 | Isto za R2 | isto | |
| 7.5 | PC1 ping | prolazi | |

---

## 8. Kratki prekid ne smije okinuti failover (prag od 3 provjere)

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 8.1 | R1 i R2: `shutdown` pa nakon ~5 s `no shutdown` na Gi2 | **nema** ni `link_down` ni `failover` u logu (`link_down` se upisuje tek nakon 3 uzastopne neuspjele provjere); stanje ostaje `normal`; link na grafu može kratko pocrveniti | |

---

## 9. Neuspjelo prebacivanje

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 9.1 | Izmijeniti par R1 tako da su odredišna mreža i next-hop prazni (ili uređaj R1 prebaciti na SSH protokol) | par se snima | |
| 9.2 | Oboriti Gi2 na R1 i R2 | za R1: `link_down`, pa `connection_error` (*Prebacivanje nije uspjelo*) i crvena obavijest; stanje `primary_down`; pokušaj se ponavlja na svakom pollu, pa se `connection_error` ponavlja svakih ~5 s; R2 normalno radi failover; aplikacija se ne ruši | |
| 9.3 | Vratiti Gi2 (`no shutdown`), pa ispraviti par R1 | R1: `link_up` (*primarni se oporavio prije nego je failover završen*), stanje `normal`; R2 ide kroz `recovering` → `failback` | |

---

## 10. Log događaja (FE09, BE17)

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 10.1 | Tab *Događaji* nakon testova 6–9 | kolone Vrijeme, Uređaj, Interfejs, Tip, Poruka; najnoviji na vrhu; boja reda po nivou (info/upozorenje/greška) | |
| 10.2 | Filter *Uređaj: R2* | samo događaji za R2 | |
| 10.3 | Filter *Tip: failover* | samo failover događaji | |
| 10.4 | Filter *Period* (od/do) koji obuhvata samo test 7 | samo događaji iz tog perioda | |
| 10.5 | *Export CSV...* | fajl se snimi; otvoriti u Excelu, kolone i dijakritika (č, ć, š, ž, đ) ispravni | |
| 10.6 | Novi događaj (oboriti Gi2) dok je tab otvoren | pojavi se sam u roku od ~2 s | |
| 10.7 | Provjera u bazi (DB Browser for SQLite): `SELECT ts, device_id, type, message FROM events ORDER BY ts DESC LIMIT 20;` | isti događaji kao u tabeli | |

---

## 11. Postavke obavijesti (FE10)

*Fajl → Postavke obavijesti...*

| # | Korak | Očekivano | Rezultat |
|---|---|---|---|
| 11.1 | Isključiti *Sistemska notifikacija*, oboriti Gi2 | samo traka u aplikaciji, bez Windows notifikacije | |
| 11.2 | Isključiti *Upozorenje u aplikaciji*, uključiti sistemsku | samo Windows notifikacija | |
| 11.3 | Isključiti tip *Pad primarnog linka* | za `link_down` nema obavijesti, za `failover` ima | |
| 11.4 | Isključiti glavni prekidač | nema nikakvih obavijesti; podopcije zasivljene | |
| 11.5 | Restart aplikacije | postavke ostaju sačuvane | |
| 11.6 | Više događaja u kratkom roku (oba rutera istovremeno) | jedna zbirna obavijest, npr. *4 nova događaja na linkovima* | |
| 11.7 | Traka u aplikaciji | sama nestane nakon ~15 s | |
| 11.8 | Stari događaji iz baze pri pokretanju | **ne** prave obavijest (samo novi) | |

---

## 12. Vraćanje laba u početno stanje

1. R1 i R2: `no shutdown` na Gi2 i Gi1.
2. Ukloniti eventualne zaostale failover rute:
   - R1: `no ip route 172.16.2.0 255.255.255.0 10.0.13.2`
   - R2: `no ip route 172.16.1.0 255.255.255.0 10.0.23.2`
3. Provjeriti da je ostala primarna ruta (`show ip route static`) i da PC1 → `ping 172.16.2.10` prolazi.
4. Ako je korišten `EMON_DB_PATH`, obrisati testnu bazu.

---

## Zapis testa

| Datum | Tester | Commit (`git rev-parse --short HEAD`) | Prošlo / ukupno | Napomene |
|---|---|---|---|---|
| | | | | |
