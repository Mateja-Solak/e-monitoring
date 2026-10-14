# E-Monitoring

Sistem za monitoring i failover mrežnih uređaja. Projekat je podeljen u module:

- `drivers/` – komunikacija sa uređajima (npr. SSH/SNMP drajveri)
- `discovery/` – otkrivanje uređaja na mreži
- `monitoring/` – prikupljanje i obrada statusa/metrika
- `failover/` – logika za prebacivanje na backup uređaj/rutu
- `db/` – modeli i pristup bazi podataka
- `ui/` – korisnički interfejs
- `tests/` – testovi

## Pokretanje projekta

1. Kloniraj repozitorijum:
   ```bash
   git clone https://github.com/Mateja-Solak/e-monitoring.git
   cd e-monitoring
   ```

2. Kreiraj i aktiviraj virtuelno okruženje:
   ```bash
   python3 -m venv venv
   source venv/bin/activate   # Windows: venv\Scripts\activate
   ```

3. Instaliraj zavisnosti:
   ```bash
   pip install -r requirements.txt
   ```

4. Pokreni testove (kad budu dodati):
   ```bash
   pytest
   ```

## Grananje i commit konvencije

- `main` – stabilna grana, samo struktura projekta i dogovoreni spojevi.
- `dev` – aktivna razvojna grana, osnova za feature grane.
- Za svaki zadatak/karticu pravi se grana od `dev` po šablonu `<KARTICA>-<kratak-opis>`, npr. `BE04-ssh`.
- Commit poruke: kratke, u imperativu, npr. `Add SSH driver for device discovery`.
- Pull request se pravi iz feature grane prema `dev`, ne direktno prema `main`.
