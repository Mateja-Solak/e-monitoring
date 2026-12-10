# E-Monitoring

Desktop aplikacija za monitoring mrežnih uređaja, automatsko otkrivanje topologije i automatski failover kada primarni link padne. Napravljena u Pythonu sa PySide6 (Qt) desktop interfejsom i podrškom za SSH i NETCONF uređaje (testirano na Cisco IOS-XE).

## Šta radi

- **Otkrivanje topologije** — BFS pretraga preko LLDP/CDP susjeda, gradi graf uređaja i linkova (`networkx`).
- **Monitoring uživo** — pozadinska nit čita status i saobraćaj svakog interfejsa svakih nekoliko sekundi i upisuje ih u bazu.
- **Automatski failover** — state machine po paru linkova (primarni/sekundarni) detektuje pad nakon N uzastopnih neuspjelih provjera i automatski prebacuje saobraćaj (izmjena statičke rute preko NETCONF-a).
- **Failback** — automatski (nakon hold-down tajmera) ili ručni (potvrda operatera), po paru.
- **Log događaja** — svaki pad linka, failover, oporavak i failback se bilježi u bazu, sa filterima i exportom u CSV.
- **Sigurno čuvanje kredencijala** — lozinke uređaja su enkriptovane (`cryptography`/Fernet) i otključavaju se master lozinkom koja se čuva samo u memoriji.
- **Obavještenja** — upozorenja u aplikaciji i sistemske notifikacije pri padu/oporavku linka, podesiva po tipu događaja.

## Tehnologije

| Sloj | Tehnologija |
|---|---|
| Interfejs | PySide6 (Qt za Python) |
| Baza podataka | SQLite + SQLAlchemy (ORM) |
| Pristup uređajima | NETCONF (`ncclient`), SSH (`netmiko`, `paramiko`) |
| Topologija | `networkx` (BFS graf uređaja/linkova) |
| Enkripcija | `cryptography` (Fernet) |
| Putanje po OS-u | `platformdirs` |
| Testovi | `pytest` |

## Struktura projekta

drivers/      komunikacija sa uređajima (SSH/NETCONF drajveri, auto-detekcija proizvođača/modela)
discovery/    otkrivanje topologije (BFS preko LLDP/CDP)
monitoring/   polling servis — periodično čitanje stanja i saobraćaja interfejsa
failover/     state machine i manager za detekciju pada i failover/failback
db/           SQLAlchemy modeli i pristup bazi (uređaji, interfejsi, linkovi, failover parovi, događaji)
ui/           PySide6 desktop interfejs (glavni prozor, graf topologije, dijalozi, log)
tests/        pytest testovi (unit + integracioni test cijelog failover scenarija)
docs/         dokumentacija laba i rezultati ručnog testiranja

## Pokretanje projekta

1. Kloniraj repozitorijum:
   ```bash
   git clone https://github.com/Mateja-Solak/e-monitoring.git
   cd e-monitoring

2. Kreiraj i aktiviraj virtuelno okruženje:
python3 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
3. Instaliraj zavisnosti:
pip install -r requirements.txt
4. Pokreni aplikaciju:
python3 main.py
5. Pokreni testove:
pytest

Konfiguracija

- Baza se podrazumijevano čuva u OS-specifičnom direktorijumu za podatke aplikacije (preko platformdirromjenljivom okruženja EMON_DB_PATH.- Pri prvom pristupu kredencijalima uređaja, aplikacija traži master lozinku — ona otključava enkriptonje sesije i nikad se ne čuva na disk.- Failover parovi (primarni/sekundarni interfejs, režim failback-a, hold-down vrijeme) se podešavaju ku aplikaciji.TestiranjeProjekat ima preko 30 test fajlova koji pokrivaju drajvere, bazu, state machine i UI komponente, plus _failover_integration.py) koji spaja prave komponente (PollingService → FailoverManager →FailoverStateMachine → events) nad pravom SQLite bazom, uz mock samo na nivou uređaja. Dodatno je urađsa virtuelnim Cisco CSR1000V ruterima — procedura i izmjerena vremena prebacivanja su udocs/failover_test.md.

Autori

Mateja Šolak · David Trivić
Elektrotehnički fakultet, Univerzitet u Banjoj Luci
