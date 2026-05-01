from pathlib import Path
import urllib.request, zipfile, io, zlib, re, time
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext

ADVANSCENE_URL = "https://www.advanscene.com/offline/datas/ADVANsCEne_NDScrc.zip"

CACHE_FILE = Path(__file__).with_name("ADVANsCEne_NDScrc.zip")
CACHE_MAX_AGE_DAYS = 7

REGION_BY_CODE = {
    "E": "U", "P": "E", "J": "J", "K": "K",
    "F": "F", "D": "G", "S": "S", "I": "I",
    "H": "NL", "X": "E", "Y": "E",
}


def crc32_file(path: Path) -> str:
    crc = 0
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            crc = zlib.crc32(chunk, crc)
    return f"{crc & 0xffffffff:08X}"


def files_are_identical(a: Path, b: Path) -> bool:
    return a.stat().st_size == b.stat().st_size and crc32_file(a) == crc32_file(b)


def read_nds_header(path: Path):
    with path.open("rb") as f:
        h = f.read(0x200)
    return h[0x0C:0x10].decode("ascii", errors="ignore").strip("\x00 ")


def region_from_game_code(game_code: str) -> str:
    return REGION_BY_CODE.get(game_code[3].upper(), "") if len(game_code) >= 4 else ""


def download_advanscene_xml(log=None, force_download=False):
    def log_msg(msg):
        if log:
            log(msg)

    use_cache = False

    if CACHE_FILE.exists() and not force_download:
        age_days = (time.time() - CACHE_FILE.stat().st_mtime) / 86400
        if age_days <= CACHE_MAX_AGE_DAYS:
            use_cache = True
            log_msg(f"Using cached database: {CACHE_FILE.name}")

    if not use_cache:
        log_msg("Downloading ADVANsCEne NDS database...")

        req = urllib.request.Request(
            ADVANSCENE_URL,
            headers={"User-Agent": "Mozilla/5.0"}
        )

        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                data = response.read()

            CACHE_FILE.write_bytes(data)
            log_msg(f"Saved database cache: {CACHE_FILE.name}")

        except Exception as e:
            if CACHE_FILE.exists():
                log_msg(f"Download failed, using old cached database instead: {e}")
            else:
                raise RuntimeError(
                    "Could not download ADVANsCEne database and no cache exists.\n"
                    "Try again later or manually place ADVANsCEne_NDScrc.zip next to this script."
                ) from e

    data = CACHE_FILE.read_bytes()

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml_name = next(n for n in z.namelist() if n.lower().endswith(".xml"))
        return ET.fromstring(z.read(xml_name))


def clean_tag(tag: str) -> str:
    return tag.split("}")[-1].lower()


def all_text_and_attrs(elem):
    values = {}

    for e in elem.iter():
        tag = clean_tag(e.tag)

        if e.text and e.text.strip():
            values.setdefault(tag, []).append(e.text.strip())

        for k, v in e.attrib.items():
            if v and v.strip():
                values.setdefault(k.lower(), []).append(v.strip())

    return values


def first(values, keys):
    for key in keys:
        key = key.lower()
        if key in values and values[key]:
            return values[key][0]
    return ""


def build_advanscene_indexes(root):
    by_crc = {}
    by_game_code = {}

    for elem in root.iter():
        values = all_text_and_attrs(elem)

        title = first(values, ["name", "title", "romname", "gamename"])
        release_no = first(values, [
            "number", "release", "release_number",
            "releasenumber", "id", "n", "imagenumber"
        ])
        serial = first(values, ["serial", "gamecode", "game_code", "code"])
        crc = first(values, ["crc", "crc32", "romcrc"])

        if not title:
            continue

        info = {
            "release": release_no or "",
            "title": title,
        }

        if crc:
            by_crc[crc.upper()] = info

        if serial:
            serial = serial.upper()
            serial = serial.replace("NTR-", "").replace("TWL-", "")
            serial = serial.split("-")[0]

            if len(serial) >= 4:
                by_game_code[serial[:4]] = info

    return by_crc, by_game_code


def format_release(release) -> str:
    release = str(release).strip()
    return release.zfill(4) if release.isdigit() else ""


def sanitize_filename_part(name: str) -> str:
    for char in '<>:"/\\|?*':
        name = name.replace(char, " - ")

    name = re.sub(r"\s+", " ", name).strip()
    return name.rstrip(". ")


def build_new_base_name(release: str, title: str, region: str) -> str:
    base = f"{release + ' ' if release else ''}{title}"

    if region:
        base += f" ({region})"

    return sanitize_filename_part(base)


def find_matching_save_files(rom: Path):
    candidates = []
    rom_stem_lower = rom.stem.lower()

    for file in rom.parent.iterdir():
        if not file.is_file():
            continue

        name_lower = file.name.lower()

        if name_lower == f"{rom_stem_lower}.sav":
            candidates.append(file)
        elif name_lower == f"{rom_stem_lower}.nds.sav":
            candidates.append(file)

    return candidates


def process_folder(folder: Path, log):
    root = download_advanscene_xml(log)
    by_crc, by_game_code = build_advanscene_indexes(root)

    processed_nds = 0
    processed_sav = 0
    processed_nds_sav = 0
    renamed_nds = 0
    renamed_saves = 0

    nds_files = sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() == ".nds"
    )

    log("")
    log(f"Found .nds files: {len(nds_files)}")
    log("")

    for rom in nds_files:
        processed_nds += 1

        crc = crc32_file(rom)
        game_code = read_nds_header(rom)
        info = by_crc.get(crc) or by_game_code.get(game_code.upper())

        if not info or not info.get("title"):
            log(f"No database match: {rom.name}")
            continue

        release = format_release(info.get("release", ""))
        title = sanitize_filename_part(info["title"])
        region = region_from_game_code(game_code)

        new_base_name = build_new_base_name(release, title, region)
        new_rom = rom.with_name(new_base_name + ".nds")

        if rom.name == new_rom.name:
            continue

        save_files = find_matching_save_files(rom)

        if new_rom.exists():
            status = "IDENTICAL" if files_are_identical(rom, new_rom) else "DIFFERENT"
            log(
                f"Could not rename: destination already exists and is {status}:\n"
                f"  origin:      {rom.name}\n"
                f"  destination: {new_rom.name}"
            )
            continue

        log("Renaming ROM:")
        log(f"  origin:      {rom.name}")
        log(f"  destination: {new_rom.name}")

        rom.rename(new_rom)
        renamed_nds += 1

        for save in save_files:
            if save.name.lower().endswith(".nds.sav"):
                processed_nds_sav += 1
            elif save.suffix.lower() == ".sav":
                processed_sav += 1

            new_save = new_rom.with_suffix(".sav")

            if save.name == new_save.name:
                continue

            if new_save.exists():
                status = "IDENTICAL" if files_are_identical(save, new_save) else "DIFFERENT"
                log(
                    f"Could not rename save: destination already exists and is {status}:\n"
                    f"  origin:      {save.name}\n"
                    f"  destination: {new_save.name}"
                )
                continue

            log("Renaming save:")
            log(f"  origin:      {save.name}")
            log(f"  destination: {new_save.name}")

            save.rename(new_save)
            renamed_saves += 1

    log("")
    log("Processed files:")
    log(f".nds: {processed_nds}")
    log(f".sav: {processed_sav}")
    log(f".nds.sav: {processed_nds_sav}")
    log("")
    log("Renamed files:")
    log(f".nds renamed: {renamed_nds}")
    log(f"saves renamed: {renamed_saves}")


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("NDS ROM Renamer")
        self.root.geometry("760x500")

        self.folder = tk.StringVar()

        top = tk.Frame(root, padx=10, pady=10)
        top.pack(fill="x")

        tk.Label(top, text="Folder:").pack(side="left")

        tk.Entry(top, textvariable=self.folder).pack(
            side="left",
            fill="x",
            expand=True,
            padx=8
        )

        tk.Button(top, text="Browse...", command=self.browse).pack(side="left")
        tk.Button(top, text="Process", command=self.process).pack(side="left", padx=(8, 0))

        self.output = scrolledtext.ScrolledText(root, wrap=tk.WORD)
        self.output.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def log(self, text):
        self.output.insert(tk.END, text + "\n")
        self.output.see(tk.END)
        self.root.update_idletasks()

    def browse(self):
        folder = filedialog.askdirectory()

        if folder:
            self.folder.set(folder)

    def process(self):
        folder = self.folder.get().strip()

        if not folder:
            messagebox.showerror("Error", "Please select a folder first.")
            return

        folder_path = Path(folder)

        if not folder_path.exists() or not folder_path.is_dir():
            messagebox.showerror("Error", "Selected path is not a valid folder.")
            return

        self.output.delete("1.0", tk.END)

        try:
            process_folder(folder_path, self.log)
            messagebox.showinfo("Done", "Processing finished.")
        except Exception as e:
            messagebox.showerror("Error", str(e))


if __name__ == "__main__":
    root = tk.Tk()
    app = App(root)
    root.mainloop()