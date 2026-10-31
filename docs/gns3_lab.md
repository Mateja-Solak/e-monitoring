# Test lab (GNS3)

Test lab sa tri Cisco rutera za razvoj i testiranje E-Monitoring aplikacije: konekcija (SSH/NETCONF/RESTCONF), otkrivanje topologije (LLDP/CDP) i failover/failback.

> Kredencijali se **ne** upisuju u repo ni u Trello. U konfiguracijama stoji `<LOZINKA>`.

## Topologija

```
                 Gi2 ── PRIMARNI ── Gi2
   PC1 ── Gi4 [R1] ────────────────────── [R2] Gi4 ── PC2
                Gi3                       Gi3
                  \                       /
                   \                     /
                   Gi2 ────[R3]──── Gi3
                       (sekundarni put)

   Management (Gi1 svih rutera) ── MGMT-SW ── Cloud (eth0 GNS3 VM) ── laptop
```

| Link | Uloga |
|---|---|
| R1 Gi2 – R2 Gi2 | primarni link |
| R1 Gi3 – R3 Gi2 | sekundarni put |
| R3 Gi3 – R2 Gi3 | sekundarni put |
| R1 Gi4 – PC1 | LAN 1 |
| R2 Gi4 – PC2 | LAN 2 |
| R1/R2/R3 Gi1 – MGMT-SW port 1/2/3 | management |
| MGMT-SW port 7 – Cloud `MGMT` (eth0) | izlaz prema laptopu |

## Adresni plan

| Uređaj | Interfejs | Adresa |
|---|---|---|
| R1 | Gi1 (MGMT) | 192.168.245.11/24 |
| R2 | Gi1 (MGMT) | 192.168.245.12/24 |
| R3 | Gi1 (MGMT) | 192.168.245.13/24 |
| R1 / R2 | Gi2 | 10.0.12.1 / 10.0.12.2 /30 |
| R1 / R3 | Gi3 / Gi2 | 10.0.13.1 / 10.0.13.2 /30 |
| R2 / R3 | Gi3 / Gi3 | 10.0.23.1 / 10.0.23.2 /30 |
| R1 / PC1 | Gi4 | 172.16.1.1 / 172.16.1.10 /24 |
| R2 / PC2 | Gi4 | 172.16.2.1 / 172.16.2.10 /24 |

**Management mreža zavisi od računara.** `192.168.245.0/24` je VMnet1 (host-only) mreža na laptopu na kojem je lab napravljen. Na drugom računaru provjeriti adresu adaptera *VMware Network Adapter VMnet1* (`ipconfig`) i prilagoditi Gi1 adrese. Koristiti adrese ispod `.128`, jer VMware DHCP dijeli `.128–.254`.

### Rutiranje

R1 i R2 imaju **samo primarnu statičku rutu** (preko Gi2). Rezervne rute namjerno nisu konfigurisane: prebacivanje na sekundarni put radi aplikacija (`apply_failover`, BE15). R3 već zna oba LAN-a.

## Zahtjevi

| Stavka | Vrijednost |
|---|---|
| GNS3 | 2.2.61 |
| GNS3 VM | 2.2.61 (ista verzija kao GNS3), VMware Workstation |
| Resursi GNS3 VM | 4 vCPU, 16 GB RAM |
| Host | min. 24 GB RAM, SSD, ~40 GB slobodno |
| Virtualizacija | Intel VT-x uključen u BIOS-u; Hyper-V, Memory integrity i Virtual Machine Platform isključeni |
| Router image | Cisco CSR1000v **17.03.05** (`csr1000v-universalk9.17.03.05-serial.qcow2`) |

Image **nije** u repou (licenca, veličina ~1,3 GB). Nabaviti ga od profesora.

## Postavljanje

1. Instalirati VMware Workstation i GNS3 2.2.61.
2. Importovati `GNS3 VM.ova` u VMware (ime ostaviti `GNS3 VM`), pa u GNS3 wizardu izabrati VMware, 4 vCPU i 16384 MB RAM-a.
3. Provjeriti u konzoli GNS3 VM (Information) da piše `KVM support available: True`.
4. Image za GNS3:
   - raspakovati `.tgz` (`tar -xzf ...`), dobija se `virtioa.qcow2`,
   - preimenovati u `csr1000v-universalk9.17.03.05-serial.qcow2`,
   - u GNS3: *File → New template → Cisco CSR1000v → Create a new version* (`17.03.05`) → *Import* → *Install on GNS3 VM*.
5. Otvoriti projekat `lab/e-monitoring-lab.gns3` (ili nacrtati topologiju prema tabeli iznad).
6. Pokretati rutere **jedan po jedan** (prvi boot traje 5–10 min).
7. Na prvom bootu:
   - na `initial configuration dialog?` odgovoriti **no**,
   - ugasiti PnP poruke: `enable` → `pnpa service discovery stop`.
8. Unijeti konfiguraciju iz `lab/configs/R1.cfg`, `R2.cfg`, `R3.cfg` (blok po blok, s pravom lozinkom).
9. Na VPCS:
   - PC1: `ip 172.16.1.10/24 172.16.1.1` → `save`
   - PC2: `ip 172.16.2.10/24 172.16.2.1` → `save`

## Provjera

Sve komande s laptopa idu u Windows `cmd` ili PowerShell, ne u VPCS konzolu.

```
ping 192.168.245.11
ssh admin@192.168.245.11
ssh -p 830 admin@192.168.245.11 -s netconf
```

- NETCONF vraća XML koji počinje s `<hello>`.
- Na ruterima `show lldp neighbors`: R1 vidi R2 i R3.
- PC1 → `ping 172.16.2.10` prolazi.

### SSH s Windows 11

Noviji OpenSSH odbija stare algoritme koje koristi IOS-XE 17.3. U `C:\Users\<ime>\.ssh\config` dodati:

```
Host 192.168.245.*
    User admin
    KexAlgorithms +diffie-hellman-group14-sha1
    HostKeyAlgorithms +ssh-rsa
    PubkeyAcceptedAlgorithms +ssh-rsa
```

## Ručni test failovera

Simulira ono što radi aplikacija.

1. PC1: `ping 172.16.2.10 -t`
2. R1 i R2: `interface GigabitEthernet2` → `shutdown` (ping pada)
3. Preusmjeriti preko R3:
   - R1: `ip route 172.16.2.0 255.255.255.0 10.0.13.2`
   - R2: `ip route 172.16.1.0 255.255.255.0 10.0.23.2`
   
   Ping ponovo prolazi.
4. Vraćanje: `no shutdown` na Gi2 oba rutera, pa ukloniti dodane rute (`no ip route ...`).

**Napomena:** u GNS3 gašenje interfejsa na jednoj strani ne obara link na drugoj, pa se za test gasi Gi2 na **oba** rutera.

## Poznati problemi

| Problem | Rješenje |
|---|---|
| `Virtualized Intel VT-x/EPT is not supported` | Uključiti VT-x u BIOS-u; isključiti Hyper-V, Memory integrity, Virtual Machine Platform; `bcdedit /set hypervisorlaunchtype off`; restart |
| `Could not find a VM named 'GNS3 VM'` | GNS3 VM nije importovan u VMware ili mu je promijenjeno ime |
| `%PNP-3-...` poruke pri bootu | Normalno; `pnpa service discovery stop` |
| `Bad command: "ssh ..."` | Komanda je ukucana u VPCS, a ne u Windows terminal |
| `Unable to negotiate ...` kod SSH-a | Vidi *SSH s Windows 11* |