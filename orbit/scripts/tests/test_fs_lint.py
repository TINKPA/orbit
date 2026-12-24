"""fs_lint.py: what it reports, what --fix-safe repairs, what it never touches."""

import json
import os
import subprocess
import sys

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "fs_lint.py")


def run(tmp_path, *args):
    env = dict(os.environ, ORBIT_CONFIG=str(tmp_path / "orbit.yaml"), HOME=str(tmp_path))
    out = subprocess.run([sys.executable, SCRIPT, *args], env=env,
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def tree(tmp_path):
    root = tmp_path / "root"
    v = root / "00_Vault/01_Identity/Doe_Jane"
    v.mkdir(parents=True)
    (v / "2026-01-02_Passport_Doe_Jane_renewal.pdf").write_bytes(b"a")
    (v / "scan001.pdf").write_bytes(b"b")                     # bad name
    (v / "2026-01-02_Passport_Doe_Jane_renewal 2.pdf").write_bytes(b"a")  # identical dup
    (v / "notes 2.txt").write_bytes(b"x")
    (v / "notes.txt").write_bytes(b"y")                       # differing dup (and bad name)
    letters = root / "00_Vault/07_Personal/Doe_John/2025-01-01_Letter_x/"
    letters.mkdir(parents=True)
    (letters / "photo1.jpg").write_bytes(b"p")                # inside a VNS bundle: ok
    (root / "00_Vault/03_Financial/Receipts").mkdir(parents=True)
    (root / "00_Vault/03_Financial/Receipts/r.pdf").write_bytes(b"r")  # owner glob: ok
    p = root / "10_Projects/2026_Admin_X/admin"
    p.mkdir(parents=True)
    target = v / "2026-01-02_Passport_Doe_Jane_renewal.pdf"
    os.symlink(str(target), p / "abs.pdf")                    # absolute link
    os.symlink("../../../00_Vault/nope.pdf", p / "gone.pdf")  # broken link
    os.symlink("../../../00_Vault/01_Identity/Doe_Jane/2026-01-02_Passport_Doe_Jane_renewal.pdf",
               p / "rel.pdf")
    os.symlink("../../../00_Vault/01_Identity/Doe_Jane/2026-01-02_Passport_Doe_Jane_renewal.pdf",
               p / "rel 2.pdf")                           # dup link with a working twin
    prot = root / "20_Areas/Locked"
    prot.mkdir(parents=True)
    os.symlink("/nowhere", prot / "dead.pdf")                 # protected: never seen
    (tmp_path / "vocab.yaml").write_text(
        "lint:\n  protected: [20_Areas/Locked]\n"
        "  vault_exempt: ['03_Financial/Receipts/*']\n")
    (tmp_path / "orbit.yaml").write_text(
        f"root: {root}\nvocab: {tmp_path}/vocab.yaml\n")
    return root


def test_report(tmp_path):
    root = tree(tmp_path)
    r = run(tmp_path)["report"]
    assert r["broken_links"] == ["10_Projects/2026_Admin_X/admin/gone.pdf -> ../../../00_Vault/nope.pdf"]
    assert r["absolute_links"] == ["10_Projects/2026_Admin_X/admin/abs.pdf"]
    assert r["dup_identical"] == ["00_Vault/01_Identity/Doe_Jane/2026-01-02_Passport_Doe_Jane_renewal 2.pdf"]
    assert r["dup_links"] == ["10_Projects/2026_Admin_X/admin/rel 2.pdf"]
    assert r["dup_differing"] == ["00_Vault/01_Identity/Doe_Jane/notes 2.txt"]
    assert sorted(r["vault_names"]) == sorted([
        "00_Vault/01_Identity/Doe_Jane/scan001.pdf",
        "00_Vault/01_Identity/Doe_Jane/notes.txt",
        "00_Vault/01_Identity/Doe_Jane/notes 2.txt"])
    assert os.path.islink(root / "10_Projects/2026_Admin_X/admin/abs.pdf")


def test_fix_safe(tmp_path):
    root = tree(tmp_path)
    out = run(tmp_path, "--fix-safe")
    assert len(out["fixed"]) == 3
    a = root / "10_Projects/2026_Admin_X/admin/abs.pdf"
    assert not os.readlink(a).startswith("/") and a.read_bytes() == b"a"
    assert not (root / "10_Projects/2026_Admin_X/admin/rel 2.pdf").exists()
    assert not (root / "00_Vault/01_Identity/Doe_Jane/2026-01-02_Passport_Doe_Jane_renewal 2.pdf").exists()
    # judgement cases stay put
    assert (root / "00_Vault/01_Identity/Doe_Jane/notes 2.txt").exists()
    assert os.path.islink(root / "10_Projects/2026_Admin_X/admin/gone.pdf")
    trash = list((tmp_path / ".Trash/fs_lint").glob("*/*"))
    assert len(trash) == 3
    again = run(tmp_path)["counts"]
    assert again["absolute_links"] == again["dup_links"] == again["dup_identical"] == 0
