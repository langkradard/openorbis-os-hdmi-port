# OpenOrbis-OS Universal HDMI & Legacy GPU Port

ชุดสคริปต์แพตช์ ISO, ระบบจัดการหน้าจอ HDMI อัตโนมัติ และเครื่องมือซ่อมการบูตหลังติดตั้งสำหรับ **OpenOrbis-OS** เพื่อเพิ่มการรองรับการ์ดจอรุ่นเก่า (**NVIDIA GeForce MX110** ลงไปจนถึง **GT 210**) และแก้ไขปัญหา **HDMI ภาพไม่ออก** ทั้งบน Live USB และหลังจากติดตั้งลงฮาร์ดดิสก์/SSD

> A non-destructive ISO patcher, universal display/HDMI mirror service, and post-install boot repair toolkit for **OpenOrbis-OS** adding native support for legacy/classic NVIDIA GPUs (from **GeForce MX110** down to **GT 210**) and fixing post-install HDMI no-signal issues.

---

## เครดิตโปรเจกต์ต้นฉบับ / Original Project Credit

โปรเจกต์นี้พัฒนาต่อยอดเป็นชุดแพตช์เสริม (patcher & compatibility toolkit) จากโปรเจกต์ต้นฉบับ:

- **ต้นฉบับ (Upstream Project)**: [OpenOrbis-OS](https://github.com/stormwiwormPI/OpenOrbis-OS)
- **ผู้สร้าง (Author / Copyright)**: **stormiewormie (`s.edits.storm`)** — [stormwiwormPI/OpenOrbis-OS](https://github.com/stormwiwormPI/OpenOrbis-OS)
- **หมายเหตุลิขสิทธิ์ (License & Redistribution Notice)**:
  - Repository นี้ **ไม่มีการแจกจ่ายไฟล์ ISO, ไบนารี, หรือ proprietary assets ของ OpenOrbis-OS** แต่อย่างใด (มีเฉพาะสคริปต์แพตช์ สคริปต์จัดการจอ/บูต และชุดทดสอบเท่านั้น)
  - ผู้ใช้งานต้องดาวน์โหลดไฟล์ ISO ต้นฉบับจากโปรเจกต์ [stormwiwormPI/OpenOrbis-OS](https://github.com/stormwiwormPI/OpenOrbis-OS) เอง แล้วจึงนำสคริปต์ในโปรเจกต์นี้ไปแพตช์ใช้งาน
  - NOT AFFILIATED WITH SONY INTERACTIVE ENTERTAINMENT.

---

## สิ่งที่เปลี่ยนแปลงจากต้นฉบับ (What Changed)

### 1. รองรับการ์ดจอรุ่นเก่าตั้งแต่ GeForce MX110 ลงไปถึง GT 210 (`build_universal_hdmi_iso.py`, `ps4os-fix-installed.sh`)
- **แยกประเภทการ์ดจอ NVIDIA ด้วย PCI Device ID ใน initramfs (`00-openorbis-gpu`)**:
  - เปิดใช้งานไดรเวอร์ `nouveau` KMS และ Mesa (`nouveau_dri.so`) แบบอัตโนมัติสำหรับการ์ด NVIDIA ที่ไม่ต้องพึ่ง external firmware ใน `/lib/firmware/nvidia` ได้แก่:
    - **Tesla (NV50 / G8x / G9x / GT2xx)**: เช่น **GeForce GT 210 / G210** (`0x0a65`, `0x0a60`, `0x0a23`, `0x065f`, `0x0a74`), GeForce 8000 / 9000 / 200 / 300
    - **Fermi (GF1xx)**: เช่น GT 4xx / 5xx / 610 / 710 / 820M
    - **Kepler (GK1xx / GK208)**: เช่น GT 710 / 720 / 730 / 740 / GTX 650–780 Ti
    - **Maxwell 1st Gen (GM107 / GM108)**: เช่น **GeForce MX110 (`0x174e`)**, **MX130 (`0x174d`)**, 840M–960M, 920MX–940MX, GTX 745 / 750 / 750 Ti
  - ตั้งค่า `options nouveau runpm=0` อัตโนมัติสำหรับกลุ่มการ์ดจอข้างต้น เพื่อป้องกันปัญหา Optimus laptop (เช่น Intel + MX110) ค้างหรือพอร์ต HDMI หลุดขณะ runtime suspend
  - ยังคงบล็อก `nouveau` อัตโนมัติเฉพาะการ์ดรุ่นใหม่ที่ต้องใช้ signed/GSP firmware ซึ่งไม่ได้ติดมากับ ISO (Maxwell 2 `GM20x`, Pascal `GP10x`, Volta `GV100`, Turing `TU1xx`, Ampere `GA1xx`, Ada `AD1xx`, Blackwell `GBxxx`) เมื่อยังไม่มี proprietary driver หรือ firmware
- **คงค่าการ์ดจอข้าม `switch_root`**: บันทึกกฎ modprobe ลงทั้ง `/etc/modprobe.d/` และ `/run/modprobe.d/` เพื่อให้การตัดสินใจใน initramfs (รวมถึงพารามิเตอร์ `ps4os.nouveau=on|off|auto`) มีผลต่อเนื่องในระบบจริงทั้งบน Live USB และดิสก์ที่ติดตั้งแล้ว
- **ป้องกัน `openorbis-drivers` ติดตั้งไดรเวอร์ที่ไม่รองรับการ์ดเก่า (`openorbis-legacy-nv-fix`)**: แพตช์ `/usr/local/sbin/openorbis-drivers` ไม่ให้เสนอติดตั้งแพ็กเกจ Debian 13 `nvidia-driver` (550+) บนการ์ดเก่ากว่า Maxwell (`< 0x1340` เช่น GT 210 / Fermi / Kepler) ซึ่งไม่รองรับการ์ดรุ่นดังกล่าวและจะ blacklist `nouveau` จนทำให้จอดำ

### 2. แก้ไขปัญหา HDMI ภาพไม่ออกหลังจากติดตั้งลงดิสก์ (`ps4os-fix-installed.sh`, `build_universal_hdmi_iso.py`)
- **ติดตั้ง post-install hook อัตโนมัติ**: ครอบ `/usr/local/sbin/openps4-install-disk` บน Live USB เพื่อเรียก `/usr/local/sbin/ps4os-fix-installed --from-installer` ทันทีหลังติดตั้งเสร็จ พร้อมคืนไฟล์ `openps4-install-disk` ต้นฉบับบนดิสก์ปลายทาง
- **แก้บั๊ก `update-grub` ไม่ทำงานใน chroot**: เปลี่ยนจาก `chroot "$MNT" command -v update-grub` (ซึ่งล้มเหลวเพราะ `command` เป็น shell builtin) เป็นการตรวจไฟล์ไบนารี `$MNT/usr/sbin/update-grub` โดยตรง
- **เลิกบังคับ `nomodeset` โดยไม่จำเป็น**:
  - เปลี่ยนเมนูเริ่มต้นของ Live USB GRUB เป็น `OpenOrbis-OS (Auto HDMI/GPU - Intel/AMD/MX110/GT210)` (เปิด KMS อัตโนมัติ ไม่บังคับ `nomodeset` เพราะเคอร์เนล Debian 13 ที่มากับ ISO ปิด `CONFIG_DRM_SIMPLEDRM`)
  - `ps4os-fix-installed.sh` ไม่ล็อก `nomodeset` หรือ `module_blacklist=nouveau` ลงดิสก์สำหรับเครื่อง Intel, AMD, GT 210–MX110 และ Optimus laptop พร้อมลบไฟล์ `/etc/modprobe.d/ps4os-gpu.conf` เก่าออก
- **แก้จอดำบนเครื่อง Legacy BIOS / CSM (พบบ่อยบนเครื่องที่ใช้ GT 210)**: ตั้งค่า `gfxpayload=1280x720x32,1280x720,1024x768x32,1024x768,keep` ทั้งบน Live USB, `/etc/default/grub.d/99-ps4os-hdmi.cfg`, และ `/etc/grub.d/42_ps4os_hdmi` เพื่อบังคับให้ GRUB เปิด framebuffer mode ก่อนส่งต่อให้เคอร์เนลแม้ใช้ `terminal_output console`
- **แก้ปัญหา SSD บูตเร็วกว่าไดรเวอร์การ์ดจอ (`openorbis-drm-wait-fix`)**: เพิ่มลูปรอ `/dev/dri/card0` (สูงสุด 6 วินาที, ถ้าพร้อมแล้วไม่หน่วง) + `udevadm settle -t 3` ใน `/home/openps4/.bash_profile` ก่อนรัน `startx` และคัดลอกไปยังดิสก์ที่ติดตั้งแล้ว
- **ซ่อมได้ทั้งจาก Live USB และในระบบที่ติดตั้งแล้ว**: รองรับการค้นหา `grub.cfg` ใต้ `/boot/efi` แบบไม่สนตัวพิมพ์เล็ก-ใหญ่ (`-iname 'grub.cfg'`), เรียก `udevadm settle` ก่อนค้นหาพาร์ติชัน, แก้สีเมนู GRUB ที่เป็น `black/black`, และรองรับการรัน `sudo ps4os-fix-installed` โดยตรงจากเครื่องที่ติดตั้งเสร็จแล้ว

### 3. ระบบจัดการหน้าจอและสะท้อนภาพ HDMI อัตโนมัติ (`openorbis_video_mirror.py`)
- ติดตั้งเป็น systemd service (`openorbis-video-mirror.service`) ทั้งบน Live USB และดิสก์ที่ติดตั้งแล้ว
- **รองรับ PRIME (Optimus เช่น Intel + MX110)**: เชื่อม `xrandr --setprovideroutputsource` ให้พอร์ต HDMI ที่ต่อกับการ์ดจอแยกแสดงผลได้ โดยเชื่อมเพียงครั้งเดียวต่อ X session (ไม่ยิงซ้ำทุก 3 วินาทีจนภาพกระพริบ)
- **จำกัดความละเอียดจอเดี่ยวไม่เกิน 1080p/1200p ก่อนลอง `--auto`**: แก้ปัญหาการ์ดรุ่นเก่าอย่าง GT 210 (HDMI 1.3a, 165 MHz) ต่อกับทีวี 4K แล้ว `--auto` เลือก 4K จนขึ้น No Signal
- **Mirror Fallback ที่ปลอดภัยกว่าเดิม**: ลองโหมดร่วมไม่เกิน 1080p → โหมดสำรอง 720p/1024x768 → `--scale-from` → `--auto --pos 0x0` (ป้องกันพอร์ต HDMI หลุดไปอยู่จอด้านข้าง `+1920+0` แล้วจอดำ)

### 4. การปรับปรุง GRUB, UI, คีย์บอร์ด, เบราว์เซอร์ และเครื่องมือวินิจฉัย
- **เมนู GRUB หลายโหมด (Live USB และ Installed Disk)**: `Auto HDMI/GPU`, `Safe graphics (nomodeset)`, `No Nouveau`, `Force HDMI on (video=HDMI-A-1/2:e)`, `Compat (IOMMU/PSR/DC off)`, `Old AMD (SI/CIK via amdgpu)`, `Force Nouveau on`
- **UI / Keyboard / Browser Fixes** (ส่งต่อไปยังดิสก์ที่ติดตั้งด้วย):
  - `openorbis-interface-list-background-fix` (`/opt/ps4os/shell/system-apps.css`): แก้พื้นหลังหน้า Settings list
  - `openorbis-network-keyboard-focus` (`/opt/ps4os/shell/shell.js`): แก้โฟกัสคีย์บอร์ดในหน้าตั้งค่าเครือข่าย
  - `openorbis-browser-proxy-regex-fix` (`/etc/python3.13/sitecustomize.py`): แก้ข้อผิดพลาด regex `\x` escape ใน `openps4d` browser proxy บน Python 3.13
- **เครื่องมือเก็บข้อมูลวิเคราะห์การ์ดจอ (`ps4os-gpu-report.sh`)**: รวม `lspci -nnk`, `/dev/dri`, `lsmod`, `modprobe.d`, `dmesg`, `xrandr --listproviders/--query`, `Xorg.log`, `99-ps4os-hdmi.cfg`, และ `/tmp/ps4os-fix-installed.log` ไว้ในไฟล์เดียว

---

## โครงสร้างไฟล์ (Repository Layout)

| ไฟล์ | หน้าที่ |
|---|---|
| `build_hdmi_mirror_iso.py` | Base ISO9660/GPT/El Torito/initramfs repacker |
| `build_universal_hdmi_iso.py` | ตัวสร้าง `OpenOrbis-OS-Universal-HDMI-v7.iso` (init-top GPU guard, GRUB, live-bottom hooks) |
| `openorbis_video_mirror.py` | บริการจัดการหน้าจอ / PRIME / HDMI mirroring (`openorbis-video-mirror`) |
| `ps4os-fix-installed.sh` | สคริปต์ตั้งค่าและซ่อม HDMI/GPU/GRUB/initramfs บนดิสก์ที่ติดตั้งแล้ว |
| `ps4os-gpu-report.sh` | สคริปต์เก็บรายงานวินิจฉัย GPU และ HDMI |
| `test_video_mirror.py` | Unit tests สำหรับ `openorbis_video_mirror.py` |
| `test_installed_hdmi_fix.py` | Unit tests สำหรับ PCI ID classifier, GRUB config, live-bottom hooks และ `ps4os-fix-installed.sh` |
| `verify_v7.py` (และ `verify_v4.py`–`verify_v6.py`) | สคริปต์ตรวจสอบความสมบูรณ์ของไฟล์ ISO หลัง build |

---

## วิธีใช้งาน (Usage)

### 1. สร้างไฟล์ ISO เวอร์ชันแพตช์ (v7)
วางไฟล์ ISO ต้นฉบับ `OpenOrbis-OS-HDMI-Fixed.iso` (SHA-256: `f060c9cb0ed844e241f81ed11ec8e45ce977fdf86468c27a4bc3a7e062896e2b`) ไว้ในโฟลเดอร์เดียวกับสคริปต์ แล้วรัน:

```bash
python build_universal_hdmi_iso.py
python verify_v7.py
```

จะได้ไฟล์ `OpenOrbis-OS-Universal-HDMI-v7.iso` พร้อมตรวจสอบ ISO9660, GRUB, initramfs CPIO/gzip, MBR และ GPT CRC อัตโนมัติ

### 2. ซ่อมเครื่องที่ติดตั้ง OpenOrbis-OS ไว้แล้วแต่ HDMI ภาพไม่ออก
บูตจาก Live USB v7 (หรือกด `Ctrl+Alt+F2` บนเครื่องที่ติดตั้งแล้ว) แล้วรัน:

```bash
sudo ps4os-fix-installed
sudo reboot
```

หากต้องการเก็บล็อกเพื่อวิเคราะห์ปัญหาการ์ดจอ:

```bash
ps4os-gpu-report
```

### 3. รัน Unit Tests

```bash
python -m unittest -v test_video_mirror.py test_installed_hdmi_fix.py
```
