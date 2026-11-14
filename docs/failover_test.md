# BE19 — Integracioni test failover scenarija

Provjera cijelog toka: pad primarnog linka → failover → oporavak → failback, u oba failback režima (automatski i ručni), uz provjeru prikaza na grafu i u logu i mjerenje vremena prebacivanja.

Test ima dva dijela:

1. **Automatizovani test bez laba**: `tests/test_failover_integration.py`.
2. **Ručni test na GNS3 labu**: procedura i rezultati ispod.

## 1. Automatizovani test (bez laba)

```
pytest tests/test_failover_integration.py -v
```

Test spaja prave komponente onako kako ih spaja `MainWindow`: `PollingService` → `FailoverManager` → `FailoverStateMachine` → `events` tabela, nad pravom SQLite bazom. Simulirani su samo uređaj (`enumerate_interfaces`) i izmjena konfiguracije (`apply_failover`/`apply_failback`).

| Test | Šta provjerava |
|---|---|
| `test_short_blip_does_not_trigger_failover` | Prekid kraći od praga (`fail_threshold`) ne pokreće failover |
| `test_full_scenario_auto_failback_after_hold_down` | Pad → failover → oporavak → failback tek nakon isteka hold-down timera; redoslijed događaja u logu |
| `test_full_scenario_manual_failback_waits_for_user` | U ručnom režimu saobraćaj ostaje na sekundarnom dok korisnik ne potvrdi |

### Greške pronađene ovim testom

| # | Problem | Popravka |
|---|---|---|
| 1 | `PollingService` je emitovao `interface_state_changed` samo pri **promjeni** stanja, a `FailoverManager` je bio spojen na taj signal. State machine traži 3 uzastopne neuspjele provjere, ali je dobijao samo jednu, pa se failover u aplikaciji **nikad ne bi pokrenuo** (isto važi za oporavak i failback). Unit testovi to nisu uhvatili jer zovu `handle_interface_state_changed` direktno više puta. | Novi signal `PollingService.interface_polled`, koji se emituje za svaki interfejs na **svakom** pollu. `MainWindow` na njega spaja `FailoverManager`. |
| 2 | U `Cisco-IOS-XE-native` modelu statička ruta ima ključ `prefix + mask`, a next-hopovi su u ugniježđenoj `fwd-list`. Primarna ruta (`172.16.2.0/24 via 10.0.12.2`) i failover ruta (`via 10.0.13.2`) su isti entry. `apply_failback` je brisao cijeli entry, **zajedno s primarnom rutom**, a provjera nakon failovera je gledala samo prefix/mask, pa je uvijek prolazila. | `NetconfDriver` sada briše i provjerava samo `fwd-list` entry failover next-hopa. Primarni next-hop ostaje netaknut. |

## 2. Ručni test na GNS3 labu

### Priprema

1. Podići lab prema `docs/gns3_lab.md` i provjeriti da `PC1 → ping 172.16.2.10` prolazi.
2. U aplikaciji dodati **R1** (`192.168.245.11`) i **R2** (`192.168.245.12`) s protokolom NETCONF i kredencijalima.
3. Pokrenuti polling (izbor uređaja u listi) i otkriti topologiju.
4. Definisati dva failover para (Prikaz → Failover parovi), jer povratni saobraćaj mora ići istim putem:

| Uređaj | Primarni | Sekundarni | Odredišna mreža | Next-hop |
|---|---|---|---|---|
| R1 | GigabitEthernet2 | GigabitEthernet3 | `172.16.2.0/24` | `10.0.13.2` |
| R2 | GigabitEthernet2 | GigabitEthernet3 | `172.16.1.0/24` | `10.0.23.2` |

Podrazumijevani parametri: polling interval 5 s, `fail_threshold = 3`, `recover_threshold = 3`. Očekivano vrijeme od pada do prebacivanja je oko 3 × 5 s + vrijeme NETCONF izmjene, što daje **~15–20 s**.

### Scenarij A — automatski failback

Oba para postaviti na **automatski** failback, hold-down 30 s.

| Korak | Akcija | Očekivano | Rezultat |
|---|---|---|---|
| A1 | PC1: `ping 172.16.2.10 -t` | ping prolazi | |
| A2 | R1 **i** R2: `interface Gi2` → `shutdown` (u GNS3 se gasi na obje strane) | ping pada; graf: Gi2 link crven | |
| A3 | čekati ~15–20 s | log: `link_down` pa `failover` za oba para; ping ponovo prolazi; graf: sekundarni put narandžast | |
| A4 | R1/R2: `show ip route 172.16.2.0` / `172.16.1.0` | ruta via `10.0.13.2` / `10.0.23.2` | |
| A5 | R1 i R2: `no shutdown` na Gi2 | nakon ~15 s log: `link_up` (RECOVERING) | |
| A6 | čekati hold-down (30 s) | log: `failback`; ping i dalje prolazi | |
| A7 | `show ip route` na R1/R2 | ostala je **samo** primarna ruta via `10.0.12.2` / `10.0.12.1` | |
| A8 | `show running-config \| include ip route` | primarna statička ruta i dalje postoji (provjera popravke #2) | |

### Scenarij B — ručni failback

Oba para postaviti na **ručni** failback.

| Korak | Akcija | Očekivano | Rezultat |
|---|---|---|---|
| B1–B5 | kao A1–A5 | | |
| B6 | čekati > 1 min | stanje ostaje `recovering`, saobraćaj ostaje na sekundarnom | |
| B7 | Failover parovi → „Vrati na primarni” za oba para, potvrditi | log: `failback`; ruta via primarni | |

### Mjerenje vremena prebacivanja

- **Prekid saobraćaja:** broj izgubljenih ping odgovora na PC1 (VPCS šalje 1 ping/s) između A2 i A3.
- **Detekcija i failover iz baze:** razlika vremena `failover` događaja i trenutka gašenja interfejsa (zapisati sat pri `shutdown`):

```sql
SELECT ts, device_id, type, message FROM events ORDER BY ts DESC LIMIT 20;
```

Baza je u `%LOCALAPPDATA%\E-Monitoring\emonitoring.db` (ili putanja iz `EMON_DB_PATH`).

### Rezultati

| Datum | Scenarij | Prekid (izgubljeni pingovi) | Pad → failover | Oporavak → failback | Prolazi |
|---|---|---|---|---|---|
| | A (auto) | | | | |
| | B (ručni) | | | | |

Napomene s testiranja:

-
