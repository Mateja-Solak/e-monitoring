# DeviceDriver interfejs — dogovorene konvencije (BE03)

Ovaj dokument opisuje dogovor između Mateje i Davida oko `DeviceDriver` interfejsa, prije implementacije konkretnih drajvera (BE04, BE05...). Kod koji ovo implementira: `drivers/base.py` i `drivers/mock.py`.

## 1. Lifecycle konekcije: Stateful + context manager

- `DeviceDriver.__init__(host, username, password, timeout=10)` čuva parametre i `self._session = None`.
- `connect()` otvara sesiju, `disconnect()` je zatvara.
- Podržan `with DeviceDriver(...) as d:` (poziva `connect()` na `__enter__`, `disconnect()` na `__exit__`).
- Sve ostale metode (`get_facts`, `get_interfaces`...) pretpostavljaju da je sesija već otvorena.

## 2. Error handling: Exceptions (ne sentinel vrijednosti)

- Bazni `DriverError(Exception)`, i tri podklase:
  - `DriverConnectionError` — konekcija ne može da se uspostavi/pukla.
  - `DriverTimeoutError` — uređaj ne odgovara na vrijeme.
  - `DriverNotSupportedError` — feature nije podržan na uređaju/platformi.
- Prazna lista (`[]`) znači "uređaj nema ništa za vratiti" (npr. LLDP isključen), NE grešku.
- Greške se signaliziraju isključivo bacanjem izuzetaka, nikad `None`/tihim fail-om.

## 3. Sync vs async: Sinhrono

- Sve metode su obične `def`, ne `async def`. Paralelizacija (ako zatreba za monitoring više uređaja) rješava se threads/multiprocessing na sloju iznad drivera, ne unutar njega.

## 4. apply_failover / apply_failback: `bool` + exception

- Vraćaju `True` pri uspjehu.
- Bacaju `DriverError` (ili podklasu) pri neuspjehu — ne vraćaju `False`.

## 5. Apstraktne metode (tačno ove, nijedna više/manje)

```python
connect(self) -> None
disconnect(self) -> None
get_facts(self) -> DeviceFacts
get_interfaces(self) -> list[Interface]
get_neighbors(self) -> list[Neighbor]
get_counters(self) -> list[Counters]
apply_failover(self, target_interface: str) -> bool
apply_failback(self, target_interface: str) -> bool
```

## 6. Dataclass modeli — tačna polja

```python
@dataclass
class DeviceFacts:
    vendor: str
    model: str
    os_version: str
    hostname: str
    serial_number: Optional[str] = None
    uptime: Optional[str] = None

@dataclass
class Interface:
    name: str
    admin_status: str      # "up"/"down", string ne enum
    oper_status: str
    ip_address: Optional[str] = None
    mac_address: Optional[str] = None
    mtu: Optional[int] = None
    speed_mbps: Optional[int] = None
    description: Optional[str] = None

@dataclass
class Neighbor:
    local_interface: str
    remote_hostname: str
    remote_interface: str
    protocol: str           # "lldp" ili "cdp"
    capabilities: list[str] = field(default_factory=list)

@dataclass
class Counters:
    interface: str
    rx_bytes: int
    tx_bytes: int
    rx_packets: int
    tx_packets: int
    rx_errors: int = 0
    tx_errors: int = 0
    rx_discards: int = 0
    tx_discards: int = 0
```

## 7. Gdje je kod

- Interfejs + modeli + izuzeci: `drivers/base.py`
- `MockDriver` (test implementacija sa fiksnim podacima + `fail_on_connect=True` flag za simulaciju greške konekcije): `drivers/mock.py`

## Za buduće konkretne drajvere

Svaki novi konkretni driver (npr. `CiscoIOSXEDriver` za BE04/BE05) mora naslijediti `DeviceDriver` iz `drivers/base.py`, implementirati svih 8 apstraktnih metoda tačno sa ovim signaturama, i vraćati podatke isključivo kroz gore navedene dataclass-ove — bez dodavanja novih polja ili mijenjanja tipova, da ostatak aplikacije (`monitoring/`, `failover/`, `ui/`) ne mora znati koji je konkretan driver ispod.
