# Brain Ring Buzzer

Brain Ring məşqi üçün iki nəfərlik buzzer sistemi. Arduino Uno düymələri mikrosaniyə
dəqiqliyi ilə oxuyur və ilk basanı kilidləyir; laptopda açılan veb panel hesabı,
timeri və səsləri idarə edir. Telefondan da idarə oluna bilir.

## Nə lazımdır

- Arduino Uno (klon olar) + USB-A/USB-B kabel
- 2 ədəd düymə (22 mm sənaye düyməsi, NO və ya NC kontakt bloku)
- Python 3 quraşdırılmış Windows laptop

## Bağlantı

| Düymə | Arduino |
|---|---|
| Komanda 1 (yaşıl) | D2 + GND |
| Komanda 2 (qırmızı) | D3 + GND |

Xarici rezistor lazım deyil — daxili pullup istifadə olunur.

Düymənin kontakt bloku NC (normalde bağlı) tipdirsə, sketch-də həmin komandanın
bayrağını dəyişmək lazımdır:

```cpp
const bool TEAM1_ACTIVE_LOW = true;    // NO blok
const bool TEAM2_ACTIVE_LOW = false;   // NC blok
```

## Quraşdırma

### 1. Arduino sketch-i (bir dəfə)

Lövhəyə sketch artıq yüklüdürsə bu addım lazım deyil — proqram lövhənin
yaddaşında qalır.

1. [Arduino IDE](https://www.arduino.cc/en/software) qur
2. `arduino/buzzer_sketch/buzzer_sketch.ino` faylını aç
3. `Tools → Board → Arduino Uno`, `Tools → Port` → CH340 portu
4. Upload

**CH340 drayveri:** klon lövhələr üçün lazımdır. Device Manager-də "Other devices"
altında sarı işarəli `USB2.0-Ser!` görünürsə drayver yoxdur —
[CH341SER](https://www.wch.cn/downloads/CH341SER_EXE.html) qur və kompüteri yenidən başlat.
Yeni versiya `cannot set com-state` xətası verirsə, 3.5 versiyasını sına.

### 2. Host proqramı

1. [Python 3](https://www.python.org/downloads/) qur — quraşdırıcıda
   **"Add python.exe to PATH"** xanasını işarələ
2. Arduino-nu USB ilə tak
3. `host/basla.bat` faylına iki dəfə klik

`basla.bat` `pyserial`-ı özü quraşdırır, serveri işə salır və brauzeri açır.
Port avtomatik tapılır. Dayandırmaq üçün konsolda **Ctrl+C**.

Windows Firewall xəbərdarlığı çıxarsa: telefondan idarə istəyirsənsə
**Allow access** (Private network kifayətdir), yoxsa Cancel — laptopda yenə işləyir.

## İstifadə

| Düymə / qısayol | İş |
|---|---|
| Raundu aç · `Space` | Raundu açır (rejimə görə dərhal və ya gecikmə ilə qonq) |
| Davam et · `Enter` | Səhv cavabdan sonra qalan vaxtı digər komandaya verir |
| Yeni sual · `Esc` | Kilidləri və saatı sıfırlayır |
| `1` / `2` | Sualın dəyəri qədər xal yazır |

Sağ yuxarıdakı **▣** telefon üçün ünvanı göstərir (eyni Wi-Fi lazımdır),
**≡** ayarları açır: komanda adları, raund rejimi, səs.

### Raund rejimləri

- **Manual** — "Raundu aç" basanda qonq dərhal çalınır
- **Tez random** — 0.4–1.5 saniyə sonra
- **Gec random** — 4–5 saniyə sonra

Qonqdan əvvəl basmaq false start sayılır: həmin komanda o sual üçün cavab
haqqını itirir və raund bağlanır — yalnız operator yenidən açanda davam edir.
Hər komanda hər suala bir dəfə cavab verə bilər.

Qonq anında ekranda heç nə dəyişmir — vizual siqnal oyunçulara səsdən əvvəl
çatardı və bu haqsız üstünlük olardı.

### Timer

Qonqdan sonra 20 saniyə işləyir. Komanda basanda dayanır və həmin komandanın
reaksiya vaxtı xalının altında görünür (məs. `03.645`). Reaksiya lövhə üzərində
ölçülür — USB gecikməsi nəticəyə təsir etmir.

## Quruluş

```
arduino/buzzer_sketch/buzzer_sketch.ino   lövhə proqramı (debounce, lockout, timing)
host/server.py                            serial körpüsü + veb server
host/ui/index.html                        interfeys
host/audios/                              qonq və düymə səsləri
host/basla.bat                            başlatma faylı
```

`host/brainring.py` ilk tkinter versiyasıdır, artıq istifadə olunmur.

## Tənzimləmə

| Nə | Harada |
|---|---|
| Qonq gecikmələri | `server.py` → `DELAYS` |
| Cavab vaxtı (20 s) | `server.py` → `ROUND_LIMIT_MS` |
| Səs uzunluqları | `ui/index.html` → `CLIP` |
| Kontakt tipi (NO/NC) | `buzzer_sketch.ino` → `TEAM*_ACTIVE_LOW` |

## Protokol

```
PC  -> lövhə:  START | RESET | LOCK1 | LOCK2
lövhə -> PC:   READY | WIN,<komanda>,<mikrosaniyə> | FALSE,<komanda>,<mikrosaniyə>
```

`WIN`-dəki rəqəm `START`-dan basışa qədər keçən vaxtdır.
