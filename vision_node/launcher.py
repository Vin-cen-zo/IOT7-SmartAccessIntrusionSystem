"""Unified interactive menu launcher untuk seluruh skrip Vision Node."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import config

BASE_DIR = config.BASE_DIR
USERNAME_PATTERN = re.compile(r"^[a-z0-9_-]+$")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}


def is_valid_username(name: str) -> bool:
    return bool(USERNAME_PATTERN.match(name)) and name not in {"unknown", "none"}


def resolve_python_executable(base_dir: Path = BASE_DIR) -> str:
    """Gunakan Python dari `.venv` lokal jika tersedia, fallback ke `sys.executable`."""
    candidates = [
        base_dir / ".venv" / "Scripts" / "python.exe",
        base_dir / ".venv" / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def get_dataset_summary(dataset_dir: Path = config.DATASET_DIR) -> Dict[str, int]:
    """Hitung jumlah file gambar per folder user valid di `dataset/`."""
    summary: Dict[str, int] = {}
    if not dataset_dir.is_dir():
        return summary

    for user_dir in sorted(dataset_dir.iterdir()):
        if not user_dir.is_dir() or not is_valid_username(user_dir.name):
            continue
        count = sum(
            1
            for p in user_dir.iterdir()
            if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
        )
        summary[user_dir.name] = count
    return summary


def models_ready(
    yunet_path: Path = config.YUNET_MODEL_PATH,
    sface_path: Path = config.SFACE_MODEL_PATH,
) -> bool:
    return yunet_path.is_file() and sface_path.is_file()


def save_env_values(
    env_path: Path,
    broker_ip: str,
    broker_port: str,
    image_sources: str,
    threshold: str,
    imagekit_private_key: str = "",
    imagekit_folder: str = "/smart-access/events",
    imagekit_upload_on: str = "all",
) -> None:
    """Tulis konfigurasi lokal ke `vision_node/.env` (file sudah di-.gitignore)."""
    content = (
        "# Konfigurasi lokal Vision Node (di-.gitignore)\n"
        f"MQTT_BROKER_IP={broker_ip}\n"
        f"MQTT_BROKER_PORT={broker_port}\n"
        f"IMAGE_SOURCES={image_sources}\n"
        f"SFACE_COSINE_THRESHOLD={threshold}\n"
        f"IMAGEKIT_PRIVATE_KEY={imagekit_private_key}\n"
        f"IMAGEKIT_FOLDER={imagekit_folder}\n"
        f"IMAGEKIT_UPLOAD_ON={imagekit_upload_on}\n"
    )
    env_path.write_text(content, encoding="utf-8")


def run_script(args: Sequence[str], python_exe: Optional[str] = None) -> int:
    """Jalankan subproses Python di direktori `vision_node/` dengan penanganan Ctrl+C."""
    exe = python_exe or resolve_python_executable()
    cmd: List[str] = [exe, *args]
    print(f"\n>>> Menjalankan: {' '.join(cmd)}\n")
    try:
        completed = subprocess.run(cmd, cwd=str(BASE_DIR))
        return completed.returncode
    except KeyboardInterrupt:
        print("\n[INFO] Eksekusi dihentikan oleh pengguna.")
        return 130


def prompt_default(label: str, default: str) -> str:
    raw = input(f"{label} [{default}]: ").strip()
    return raw if raw else default


def print_header() -> None:
    py_exe = resolve_python_executable()
    venv_tag = ".venv" if ".venv" in py_exe else "system"
    model_status = "SIAP" if models_ready() else "BELUM DIUNDUH (pilih menu 5)"
    users = get_dataset_summary()
    users_str = (
        ", ".join(f"{name} ({cnt})" for name, cnt in users.items())
        if users
        else "Kosong (pilih menu 4)"
    )

    print("=" * 64)
    print("  Smart Access & Intrusion System — Vision Node Launcher")
    print("=" * 64)
    print(f"  Python   : {venv_tag} ({py_exe})")
    print(f"  Models   : {model_status}")
    print(f"  Dataset  : {users_str}")
    sources_display = ",".join(config.IMAGE_SOURCES)
    ik_status = (
        f"AKTIF ({config.IMAGEKIT_UPLOAD_ON} -> {config.IMAGEKIT_FOLDER})"
        if config.IMAGEKIT_PRIVATE_KEY
        else "NONAKTIF (isi IMAGEKIT_PRIVATE_KEY di .env)"
    )
    print(
        f"  Config   : MQTT={config.MQTT_BROKER_IP}:{config.MQTT_BROKER_PORT} | "
        f"SRC={sources_display} | THR={config.SFACE_COSINE_THRESHOLD}"
    )
    print(f"  ImageKit : {ik_status}")
    print("-" * 64)
    print("  [1] Jalankan Vision Node (MQTT Live)")
    print("  [2] Jalankan Vision Node (Dry-Run / Uji Lokal Tanpa Broker)")
    print("  [3] Jalankan Vision Node (Headless / Tanpa GUI)")
    print("  [4] Rekam Dataset Wajah User (Enroll)")
    print("  [5] Unduh Model ONNX YuNet & SFace")
    print("  [6] Jalankan Unit & Smoke Test")
    print("  [7] Lihat Detail Dataset User")
    print("  [8] Atur Konfigurasi Lokal (.env)")
    print("  [0] Keluar")
    print("=" * 64)


def action_run_vision(dry_run: bool = False, no_gui: bool = False) -> None:
    if not models_ready():
        print("\n[WARN] Model ONNX belum ditemukan. Jalankan menu [5] terlebih dahulu.")
        return

    cmd = ["main.py"]
    if dry_run:
        cmd.append("--dry-run")
    if no_gui:
        cmd.append("--no-gui")

    custom = input("Override source/broker? (y/N): ").strip().lower()
    if custom == "y":
        default_src = ",".join(config.IMAGE_SOURCES)
        source = prompt_default(
            "Image source(s) (pisahkan koma untuk multi-kamera, mis. front=0,side=http://...)",
            default_src,
        )
        cmd.extend(["--source", source])
        if not dry_run:
            broker = prompt_default("MQTT Broker IP", config.MQTT_BROKER_IP)
            port = prompt_default("MQTT Broker Port", str(config.MQTT_BROKER_PORT))
            cmd.extend(["--broker", broker, "--port", port])

    run_script(cmd)


def action_enroll() -> None:
    if not config.YUNET_MODEL_PATH.is_file():
        print("\n[WARN] Model YuNet belum ditemukan. Jalankan menu [5] terlebih dahulu.")
        return

    username = input("Username (lowercase ASCII tanpa spasi, mis. andi): ").strip()
    if not is_valid_username(username):
        print(
            f"[ERROR] Username '{username}' tidak valid. "
            "Gunakan huruf kecil ASCII tanpa spasi dan bukan 'unknown'/'none'."
        )
        return

    count = prompt_default("Jumlah foto", "5")
    if not count.isdigit() or int(count) < 1:
        print("[ERROR] Jumlah foto harus berupa angka >= 1.")
        return

    auto = input("Mode auto-capture tiap 1.5 detik? (y/N): ").strip().lower() == "y"
    cmd = ["enroll.py", "--user", username, "--count", count]
    if auto:
        cmd.append("--auto")
    run_script(cmd)


def action_download_models() -> None:
    force = input("Paksa unduh ulang meski sudah ada? (y/N): ").strip().lower() == "y"
    cmd = ["download_models.py"]
    if force:
        cmd.append("--force")
    run_script(cmd)


def action_run_tests() -> None:
    run_script(["-m", "unittest", "test_vision_node.py", "-v"])


def action_show_dataset() -> None:
    users = get_dataset_summary()
    print(f"\nFolder dataset: {config.DATASET_DIR}")
    if not users:
        print("  (Belum ada folder user valid. Gunakan menu [4] untuk enroll.)")
        return
    for name, count in users.items():
        status = "OK" if count >= 3 else "PERLU MIN. 3 FOTO"
        print(f"  - {name:<16} : {count} foto [{status}]")


def action_configure_env() -> None:
    env_path = BASE_DIR / ".env"
    print(f"\nMengatur konfigurasi lokal: {env_path}")
    broker_ip = prompt_default("MQTT_BROKER_IP", config.MQTT_BROKER_IP)
    broker_port = prompt_default("MQTT_BROKER_PORT", str(config.MQTT_BROKER_PORT))
    image_sources = prompt_default("IMAGE_SOURCES", ",".join(config.IMAGE_SOURCES))
    threshold = prompt_default("SFACE_COSINE_THRESHOLD", str(config.SFACE_COSINE_THRESHOLD))
    ik_key = prompt_default(
        "IMAGEKIT_PRIVATE_KEY (kosongkan untuk nonaktif)", config.IMAGEKIT_PRIVATE_KEY
    )
    ik_folder = prompt_default("IMAGEKIT_FOLDER", config.IMAGEKIT_FOLDER)
    ik_upload_on = prompt_default(
        "IMAGEKIT_UPLOAD_ON (all/none/valid,unknown,alert)", config.IMAGEKIT_UPLOAD_ON
    )

    save_env_values(
        env_path,
        broker_ip,
        broker_port,
        image_sources,
        threshold,
        imagekit_private_key=ik_key,
        imagekit_folder=ik_folder,
        imagekit_upload_on=ik_upload_on,
    )
    print(f"[OK] Konfigurasi disimpan ke {env_path}.")
    print("[INFO] Restart launcher agar nilai header memperbarui konfigurasi terbaru.")


def main() -> int:
    actions = {
        "1": lambda: action_run_vision(dry_run=False, no_gui=False),
        "2": lambda: action_run_vision(dry_run=True, no_gui=False),
        "3": lambda: action_run_vision(dry_run=False, no_gui=True),
        "4": action_enroll,
        "5": action_download_models,
        "6": action_run_tests,
        "7": action_show_dataset,
        "8": action_configure_env,
    }

    try:
        while True:
            print_header()
            choice = input("Pilih menu [0-8]: ").strip()
            if choice == "0":
                print("Keluar dari Vision Node Launcher.")
                return 0

            action = actions.get(choice)
            if action is None:
                print(f"[WARN] Pilihan tidak dikenal: '{choice}'")
            else:
                action()

            input("\nTekan Enter untuk kembali ke menu...")
    except (KeyboardInterrupt, EOFError):
        print("\nKeluar dari Vision Node Launcher.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
