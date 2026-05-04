# Warehouse Assist

Barcode-scanning assistant for warehouse PICK and PACK workflows.  
Uses a laptop camera (or a saved image) to scan barcodes and validate them against an order manifest.

---

## Environment

Use the **project venv** at `.venv/` — it has all dependencies and won't touch your global Python.

```bash
# Activate (run once per terminal session)
source .venv/bin/activate

# Deactivate when done
deactivate
```

### First-time setup

```bash
cd /home/yash/AI_Guidance/workshop/warehouse-assist

python3 -m venv .venv
source .venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt
```

> `opencv-python` is pulled in automatically by `qreader`.  
> `zxing-cpp` (optional) adds a third engine; install it if available for your Python version.

---

## Running

### Single image scan

```bash
python main.py --image img1.jpeg
```

Outputs:
- `<name>_scan.json` — barcode report (products found, order matches, suggestions)
- `<name>_annotated.jpg` — image with coloured polygons and labels drawn on

Custom output path:
```bash
python main.py --image img1.jpeg --out report.json
```

### Live webcam

```bash
python main.py                      # PICK mode, camera 0
python main.py --mode pack          # PACK mode
python main.py --camera 1           # different camera index
python main.py --width 1920 --height 1080
```

Save session video + JSON:
```bash
python main.py --save
```

Run headless (no display window):
```bash
python main.py --save --no-display
```

---

## Barcode engines

Three scanning engines are available. Toggle at runtime with the **E key**, or set at startup:

| Engine     | Library    | Best for                                      |
|------------|------------|-----------------------------------------------|
| `qreader`  | WeChatQRCode (DNN) | QR codes under blur, rotation, distance — most robust |
| `pyzbar`   | zbar       | 1-D barcodes (Code128, EAN, UPC)              |
| `combined` | all above  | Maximum coverage, slowest                     |
| `zxing`    | zxing-cpp  | Fast all-rounder (if installed)               |

```bash
# Start with a specific engine
python main.py --engine pyzbar
python main.py --engine combined
```

Default: `qreader` if available, else `zxing`, else first available.

---

## Camera hotkeys

| Key | Action |
|-----|--------|
| `Q` | Quit |
| `N` | Next box |
| `P` | Previous box |
| `M` | Toggle PICK / PACK mode |
| `R` | Reset current box scan counts |
| `T` | Type a barcode manually |
| `E` | Cycle barcode engine |
| `S` | Save snapshot of current frame |

---

## Data files

| File | Purpose |
|------|---------|
| `data/sample_order.json` | Order manifest (boxes + items) |
| `data/product_db.json`   | Known products (barcode → name/SKU) |

Paste `product_db_entries` from a `_scan.json` report into `product_db.json` to teach the system new barcodes.
