"""Offline specification & invariant tests for Android JDK 17-21 detection in scripts/build-android.ps1.

Note: PowerShell (pwsh) is unavailable in headless Linux containers. This suite:
1. Verifies the actual scripts/build-android.ps1 contains every required guard and error path.
2. Tests a faithful Python simulation of the exact JDK resolution state machine across:
   - Matching JDK 17 in JAVA_HOME
   - Java 26 in JAVA_HOME with JDK 17 auto-discovered on disk
   - Java 26 on PATH java vs JDK 17 on PATH javac conflict (auto-selects complete JDK 17 root)
   - Split/mismatched java and javac with no complete JDK 17-21 (fails closed)
   - Missing JDK (fails closed)
   - Unsupported JDK 26 only / JDK 11 only (fails closed, never silently selected)
   - Broken JAVA_HOME missing javac (warns and falls back safely or fails closed)
   - Version parser handling for JDK 17, JDK 21, JDK 26, javac 17, and malformed output
   - Unreadable/null version output under StrictMode guard
"""

from __future__ import annotations

import os
import re
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple


REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_ANDROID_PS1 = REPO_ROOT / "scripts" / "build-android.ps1"


def parse_java_major(raw_output: Optional[str]) -> Optional[int]:
    """Mirror Get-JavaMajorVersion regex behavior from scripts/build-android.ps1."""
    if raw_output is None:
        return None
    text = raw_output.strip()
    m = re.search(r'version "(\d+)(?:\.(\d+))?', text)
    if m:
        return int(m.group(1))
    m2 = re.search(r"javac\s+(\d+)(?:\.(\d+))?", text)
    if m2:
        return int(m2.group(1))
    return 0


@dataclass
class FakeJdkFs:
    """In-memory fake filesystem mapping executable paths -> major version (or None on exec failure)."""

    executables: Dict[str, Optional[int]]

    def exists(self, path: str) -> bool:
        return path in self.executables

    def major(self, path: str) -> Optional[int]:
        return self.executables.get(path)


def _norm_dir(path: str) -> str:
    return os.path.normpath(os.path.dirname(path)).rstrip("\\/").lower()


def _parent_dir(path: str) -> str:
    return os.path.dirname(path.rstrip("\\/"))


def resolve_jdk_like_ps1(
    fs: FakeJdkFs,
    java_home: Optional[str],
    path_java: Optional[str],
    path_javac: Optional[str],
    scanned_roots: List[str],
) -> Tuple[bool, Optional[str], Optional[str], List[str], str]:
    """Mirror scripts/build-android.ps1 JDK 17-21 detection state machine.

    Returns: (ok, selected_java_cmd, selected_javac_cmd, warnings, message)
    """
    warnings: List[str] = []
    java_cmd: Optional[str] = None
    javac_cmd: Optional[str] = None

    candidate_roots: List[str] = []
    if java_home:
        candidate_roots.append(java_home)
    if path_java:
        pj_root = _parent_dir(_parent_dir(path_java))
        if pj_root:
            candidate_roots.append(pj_root)
    if path_javac:
        pjc_root = _parent_dir(_parent_dir(path_javac))
        if pjc_root:
            candidate_roots.append(pjc_root)
    candidate_roots.extend(scanned_roots)

    java_home_valid = False
    if java_home:
        jh_java = f"{java_home.rstrip('/')}/bin/java.exe"
        jh_javac = f"{java_home.rstrip('/')}/bin/javac.exe"
        if fs.exists(jh_java) and fs.exists(jh_javac):
            jm = fs.major(jh_java)
            jcm = fs.major(jh_javac)
            java_cmd = jh_java
            javac_cmd = jh_javac
            if jm is not None and jcm is not None and jm == jcm and 17 <= jm <= 21:
                java_home_valid = True
        else:
            warnings.append("JAVA_HOME_MISSING_BIN")

    if java_cmd:
        actual_java_dir = _norm_dir(java_cmd)
        if path_java and _norm_dir(path_java) != actual_java_dir:
            warnings.append("CONFLICT_PATH_JAVA")
        if path_javac and _norm_dir(path_javac) != actual_java_dir:
            warnings.append("CONFLICT_PATH_JAVAC")
    elif path_java and path_javac and _norm_dir(path_java) != _norm_dir(path_javac):
        warnings.append("CONFLICT_PATH_SPLIT")

    if not java_home_valid:
        compatible = None
        seen = set()
        for root in candidate_roots:
            if root in seen:
                continue
            seen.add(root)
            cj = f"{root.rstrip('/')}/bin/java.exe"
            cjc = f"{root.rstrip('/')}/bin/javac.exe"
            if fs.exists(cj) and fs.exists(cjc):
                ji = fs.major(cj)
                jci = fs.major(cjc)
                if ji is not None and jci is not None and ji == jci and 17 <= ji <= 21:
                    compatible = (root, cj, cjc, ji)
                    if ji == 17:
                        break
        if compatible:
            warnings.append(f"AUTO_SELECTED_JDK_{compatible[3]}")
            java_cmd = compatible[1]
            javac_cmd = compatible[2]
        else:
            if not java_cmd and path_java:
                java_cmd = path_java
            if not javac_cmd and path_javac:
                javac_cmd = path_javac

    if not java_cmd or not fs.exists(java_cmd) or not javac_cmd or not fs.exists(javac_cmd):
        return False, java_cmd, javac_cmd, warnings, "ERROR_MISSING_JDK"

    if _norm_dir(java_cmd) != _norm_dir(javac_cmd):
        return False, java_cmd, javac_cmd, warnings, "ERROR_DIFFERENT_JDK_DIRS"

    final_j = fs.major(java_cmd)
    final_jc = fs.major(javac_cmd)
    if final_j is None or final_jc is None or final_j != final_jc:
        return False, java_cmd, javac_cmd, warnings, "ERROR_VERSION_MISMATCH"

    if final_j < 17 or final_j > 21:
        return False, java_cmd, javac_cmd, warnings, f"ERROR_UNSUPPORTED_JDK_{final_j}"

    return True, java_cmd, javac_cmd, warnings, f"OK_JDK_{final_j}"


class AndroidJdkDetectionScriptInvariantsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.content = BUILD_ANDROID_PS1.read_text(encoding="utf-8")

    def test_script_enforces_strict_mode_and_javac_same_dir_check(self) -> None:
        self.assertIn("Set-StrictMode -Version Latest", self.content)
        self.assertIn("$JavaBinDir -ine $JavacBinDir", self.content)
        self.assertIn("java and javac belong to DIFFERENT JDK installations!", self.content)

    def test_script_enforces_jdk_17_to_21_cap_and_rejects_incompatible(self) -> None:
        self.assertIn("$FinalJavaInfo.Major -lt 17 -or $FinalJavaInfo.Major -gt 21", self.content)
        self.assertIn("Unsupported JDK major version", self.content)
        self.assertIn("Android Gradle Plugin 8.11.1 and Gradle 8.13 require JDK 17 (recommended) through JDK 21.", self.content)

    def test_script_checks_path_java_and_javac_conflicts_and_null_safe_major(self) -> None:
        self.assertIn("Conflicting java executable detected on PATH!", self.content)
        self.assertIn("Conflicting JDK installations detected!", self.content)
        self.assertIn('$jMaj = if ($jInfo) { $jInfo.Major } else { "unknown" }', self.content)
        self.assertIn('$jcMaj = if ($jcInfo) { $jcInfo.Major } else { "unknown" }', self.content)

    def test_script_scans_path_derived_and_standard_windows_jdk_roots(self) -> None:
        self.assertIn("C:\\Program Files\\Eclipse Adoptium", self.content)
        self.assertIn("C:\\Program Files\\Android\\Android Studio\\jbr", self.content)
        self.assertIn("$PathJavacRoot = Split-Path -Parent $PathJavacBinDir", self.content)
        self.assertIn("$PathJavaRoot = Split-Path -Parent $PathJavaBinDir", self.content)

    def test_script_preserves_debug_target_and_truthful_signing_labels(self) -> None:
        self.assertIn('[ValidateSet("debug", "apk", "bundle", "all", "release")]', self.content)
        self.assertIn("DEBUG_DEV_ONLY", self.content)
        self.assertIn("UNSIGNED_EVALUATION_ONLY", self.content)
        self.assertIn("SIGNED_PRODUCTION", self.content)


class AndroidJdkDetectionLogicTests(unittest.TestCase):
    def test_version_parser_handles_jdk_17_21_26_and_javac(self) -> None:
        self.assertEqual(parse_java_major('openjdk version "17.0.18" 2026-01-20'), 17)
        self.assertEqual(parse_java_major('openjdk version "21.0.6" 2025-01-21'), 21)
        self.assertEqual(parse_java_major('java version "26.0.2" 2026-07-21'), 26)
        self.assertEqual(parse_java_major("javac 17.0.18"), 17)
        self.assertEqual(parse_java_major("javac 26.0.2"), 26)
        self.assertEqual(parse_java_major("garbage output"), 0)
        self.assertIsNone(parse_java_major(None))

    def test_valid_matching_jdk_17_in_java_home(self) -> None:
        fs = FakeJdkFs({
            "C:/JDK17/bin/java.exe": 17,
            "C:/JDK17/bin/javac.exe": 17,
        })
        ok, j, jc, warns, msg = resolve_jdk_like_ps1(
            fs, "C:/JDK17", "C:/JDK17/bin/java.exe", "C:/JDK17/bin/javac.exe", []
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "OK_JDK_17")
        self.assertEqual(j, "C:/JDK17/bin/java.exe")
        self.assertEqual(jc, "C:/JDK17/bin/javac.exe")
        self.assertEqual(warns, [])

    def test_java_26_in_java_home_auto_discovers_jdk_17(self) -> None:
        fs = FakeJdkFs({
            "C:/JDK26/bin/java.exe": 26,
            "C:/JDK26/bin/javac.exe": 26,
            "C:/Adoptium/jdk-17/bin/java.exe": 17,
            "C:/Adoptium/jdk-17/bin/javac.exe": 17,
            "C:/Adoptium/jdk-21/bin/java.exe": 21,
            "C:/Adoptium/jdk-21/bin/javac.exe": 21,
        })
        ok, j, jc, warns, msg = resolve_jdk_like_ps1(
            fs,
            "C:/JDK26",
            "C:/JDK26/bin/java.exe",
            "C:/Adoptium/jdk-17/bin/javac.exe",
            ["C:/Adoptium/jdk-21", "C:/Adoptium/jdk-17"],
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "OK_JDK_17")
        self.assertEqual(j, "C:/Adoptium/jdk-17/bin/java.exe")
        self.assertEqual(jc, "C:/Adoptium/jdk-17/bin/javac.exe")
        self.assertIn("CONFLICT_PATH_JAVAC", warns)
        self.assertIn("AUTO_SELECTED_JDK_17", warns)

    def test_path_java_26_vs_custom_path_javac_17_auto_selects_complete_jdk_17(self) -> None:
        fs = FakeJdkFs({
            "C:/JDK26/bin/java.exe": 26,
            "D:/CustomTools/jdk-17/bin/java.exe": 17,
            "D:/CustomTools/jdk-17/bin/javac.exe": 17,
        })
        ok, j, jc, warns, msg = resolve_jdk_like_ps1(
            fs,
            None,
            "C:/JDK26/bin/java.exe",
            "D:/CustomTools/jdk-17/bin/javac.exe",
            [],
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "OK_JDK_17")
        self.assertEqual(j, "D:/CustomTools/jdk-17/bin/java.exe")
        self.assertIn("CONFLICT_PATH_SPLIT", warns)

    def test_split_jdk_with_no_complete_jdk_17_fails_closed(self) -> None:
        fs = FakeJdkFs({
            "C:/JDK26/bin/java.exe": 26,
            "C:/Broken17/bin/javac.exe": 17,
        })
        ok, _, _, warns, msg = resolve_jdk_like_ps1(
            fs,
            None,
            "C:/JDK26/bin/java.exe",
            "C:/Broken17/bin/javac.exe",
            [],
        )
        self.assertFalse(ok)
        self.assertEqual(msg, "ERROR_DIFFERENT_JDK_DIRS")
        self.assertIn("CONFLICT_PATH_SPLIT", warns)

    def test_missing_jdk_fails_closed(self) -> None:
        fs = FakeJdkFs({})
        ok, _, _, _, msg = resolve_jdk_like_ps1(fs, None, None, None, [])
        self.assertFalse(ok)
        self.assertEqual(msg, "ERROR_MISSING_JDK")

    def test_unsupported_java_26_only_never_silently_used(self) -> None:
        fs = FakeJdkFs({
            "C:/JDK26/bin/java.exe": 26,
            "C:/JDK26/bin/javac.exe": 26,
        })
        ok, _, _, _, msg = resolve_jdk_like_ps1(
            fs, "C:/JDK26", "C:/JDK26/bin/java.exe", "C:/JDK26/bin/javac.exe", []
        )
        self.assertFalse(ok)
        self.assertEqual(msg, "ERROR_UNSUPPORTED_JDK_26")

    def test_unsupported_java_11_only_never_silently_used(self) -> None:
        fs = FakeJdkFs({
            "C:/JDK11/bin/java.exe": 11,
            "C:/JDK11/bin/javac.exe": 11,
        })
        ok, _, _, _, msg = resolve_jdk_like_ps1(
            fs, "C:/JDK11", "C:/JDK11/bin/java.exe", "C:/JDK11/bin/javac.exe", []
        )
        self.assertFalse(ok)
        self.assertEqual(msg, "ERROR_UNSUPPORTED_JDK_11")

    def test_broken_java_home_missing_javac_and_null_exec_fail_closed(self) -> None:
        fs_missing_javac = FakeJdkFs({"C:/BrokenHome/bin/java.exe": 17})
        ok, _, _, warns, msg = resolve_jdk_like_ps1(fs_missing_javac, "C:/BrokenHome", None, None, [])
        self.assertFalse(ok)
        self.assertIn("JAVA_HOME_MISSING_BIN", warns)
        self.assertEqual(msg, "ERROR_MISSING_JDK")

        fs_null_exec = FakeJdkFs({
            "C:/Corrupt/bin/java.exe": None,
            "C:/Corrupt/bin/javac.exe": None,
        })
        ok2, _, _, _, msg2 = resolve_jdk_like_ps1(fs_null_exec, "C:/Corrupt", None, None, [])
        self.assertFalse(ok2)
        self.assertEqual(msg2, "ERROR_VERSION_MISMATCH")


if __name__ == "__main__":
    unittest.main()
