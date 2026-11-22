# Lab ruter — 81.93.69.126

Analiza lab rutera radi utvrđivanja podržanih protokola i YANG modela.

## Osnovni podaci

| Stavka | Vrijednost |
|---|---|
| Hostname | R2 |
| Proizvođač | Cisco |
| Model | CSR1000V (VXE, virtuelni ruter) |
| OS | Cisco IOS-XE |
| Verzija | 17.3.5 (17.03.05), Amsterdam, RELEASE SOFTWARE (fc2) |
| Management interfejs | GigabitEthernet4 — 81.93.69.126 |
| Operating mode | Autonomous |

## Dostupnost portova

| Port | Protokol | Status |
|---|---|---|
| 22 | SSH | otvoren |
| 830 | NETCONF | otvoren |
| 443 | RESTCONF | otvoren |
| 57400 | gNMI | zatvoren/filtriran |

## LLDP / CDP

- **LLDP**: nije uključen (`% LLDP is not enabled`)
- **CDP**: uključen, otkriveni susjedi:
  - `R1.mtel.ba` (Gig 2 ↔ Gig 3, Gig 4 ↔ Gig 1) — CSR1000V
  - `R3.mtel.ba` (Gig 3 ↔ Gig 2) — CSR1000V

## NETCONF / RESTCONF

- `netconf-yang` prisutan u running-config → **NETCONF uključen**
- `restconf` prisutan u running-config → **RESTCONF uključen**
- NETCONF server je zasnovan na **Tail-f ConfD** (vidljivo iz `tail-f.com` capabilities i `confd-monitoring` modula).
- Podržane NETCONF osnovne capabilities: `base:1.0`, `base:1.1`, `writable-running`, `rollback-on-error`, `validate:1.0/1.1`, `xpath`, `notification:1.0/1.1`, `interleave`, `with-defaults`, `yang-library:1.0`.
- **Nema `:candidate` ni `:startup` capability** — uređaj podržava samo `writable-running`, što znači da se izmjene pišu direktno u running config (nema candidate/commit radnog toka).

### Ključni YANG moduli (iz `<hello>` capabilities)

- **IETF standardni**: `ietf-interfaces`, `ietf-ip`, `ietf-routing`, `ietf-ospf`, `ietf-netconf-monitoring`, `ietf-netconf-notifications`, `ietf-yang-push`, `ietf-restconf-monitoring`, `ietf-yang-library`
- **OpenConfig**: `openconfig-interfaces`, `openconfig-bgp`, `openconfig-system`, `openconfig-platform`, `openconfig-mpls`, `openconfig-lldp`, `openconfig-acl`, `openconfig-network-instance`, `openconfig-vlan`
- **Cisco native (proizvođač-specifični)**: `Cisco-IOS-XE-native` (pokriva CLI/running-config u cjelini), te desetine modula po feature-u — `Cisco-IOS-XE-bgp`, `-ospf`, `-cdp`, `-lldp`, `-interfaces-oper`, `-platform`, `-crypto`, `-nat`, `-qos`, `-mpls`, itd.
- **SNMP MIB-ovi izloženi kao YANG (`smiv2:*`)**: npr. `IF-MIB`, `LLDP-MIB`, `OSPF-MIB`, `BGP4-MIB`, `ENTITY-MIB` — legacy MIB-ovi dostupni i preko NETCONF/YANG sloja.
- **Tail-f/ConfD upravljački moduli**: `tailf-common`, `tailf-netconf-monitoring`, `tailf-confd-monitoring`.

Potpuna lista (preko 300 capabilities) nalazi se u `tests/fixtures/netconf_hello.xml`.

## gNMI

Port 57400 zatvoren/filtriran — gNMI vjerovatno nije konfigurisan ili je blokiran na interfejsu. Nije dalje testirano.

## Fixture fajlovi

- `tests/fixtures/show_version.txt` — sirovi izlaz `show version`, `show lldp neighbors`, `show cdp neighbors`, `show running-config | include netconf/restconf`, `show ip interface brief`.
- `tests/fixtures/netconf_hello.xml` — NETCONF `<hello>` capabilities izlaz (puna lista YANG modela i NETCONF capabilities).

## Napomena o kredencijalima

Kredencijali za pristup uređaju nisu i neće biti upisani ni u ovaj dokument, ni u fixture fajlove, ni u Trello.
