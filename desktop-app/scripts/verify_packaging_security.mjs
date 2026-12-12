#!/usr/bin/env node
/**
 * NEXORA AI — Desktop Packaging Security Verification Script (Phase 24)
 *
 * Verifies:
 * 1. desktop-app/package.json excludes certs/, private keys, .env secrets, and local DBs.
 * 2. Packaged output directories (win-unpacked, dist-backend, or --target <dir>) contain
 *    zero forbidden private keys, sensitive certificates, .env files, or embedded PEM keys.
 *
 * Exits with code 0 on pass and code 1 if any forbidden sensitive artifact is detected.
 */

import * as fs from 'node:fs';
import * as path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const desktopDir = path.resolve(__dirname, '..');

const FORBIDDEN_EXTENSIONS = new Set([
  '.key',
  '.pem',
  '.p12',
  '.pfx',
  '.jks',
  '.keystore',
  '.kdbx',
  '.ppk',
  '.ovpn',
  '.csr',
  '.der',
]);

const FORBIDDEN_BASENAMES = new Set([
  '.env',
  'id_rsa',
  'id_ed25519',
  'id_ecdsa',
  'credentials.json',
  'secrets.json',
]);

const ALLOWED_PUBLIC_CA_BASENAMES = new Set(['cacert.pem']);
const PRIVATE_KEY_HEADER_REGEX = /-----BEGIN\s+(?:[A-Z0-9\s]+)?PRIVATE\s+KEY-----/;
const TEXT_INSPECTION_MAX_BYTES = 256 * 1024;

function validatePackageJsonConfig(pkgPath) {
  const errors = [];
  const pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf-8'));
  const extraResources = pkg?.build?.extraResources;
  if (!Array.isArray(extraResources)) {
    return ['desktop-app/package.json is missing build.extraResources'];
  }

  const checkTarget = (targetName, requiredRules) => {
    const entry = extraResources.find((item) => item && item.to === targetName);
    if (!entry || !Array.isArray(entry.filter)) {
      errors.push(`Missing extraResources filter for target "${targetName}"`);
      return;
    }
    const rules = new Set(entry.filter.map(String));
    for (const rule of requiredRules) {
      if (!rules.has(rule)) {
        errors.push(`extraResources target "${targetName}" is missing exclusion rule: ${rule}`);
      }
    }
  };

  checkTarget('backend', [
    '!**/certs/**',
    '!**/*.key',
    '!**/*.pem',
    '!**/*.p12',
    '!**/*.pfx',
    '!**/*.jks',
    '!**/.env',
    '!**/.env.*',
    '!**/*.db',
    '!**/uploads/**',
  ]);

  checkTarget('desktop-agent', [
    '!**/certs/**',
    '!**/*.key',
    '!**/*.pem',
    '!**/.env',
    '!**/.env.*',
  ]);

  checkTarget('dist-backend', [
    '!**/certs/**',
    '!**/*.key',
    '!**/*.pem',
    '!**/*.p12',
    '!**/*.pfx',
    '!**/.env',
    '!**/.env.*',
  ]);

  return errors;
}

function scanDirectory(rootDir) {
  const findings = [];
  let scannedFiles = 0;

  if (!fs.existsSync(rootDir)) {
    return { scannedFiles, findings };
  }

  const walk = (currentDir) => {
    const entries = fs.readdirSync(currentDir, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(currentDir, entry.name);
      const relPath = path.relative(rootDir, fullPath).split(path.sep).join('/');

      if (entry.isDirectory()) {
        if (entry.name.toLowerCase() === 'certs') {
          findings.push(`${relPath}: forbidden certs/ directory present in packaged output`);
        } else if (entry.name.toLowerCase() === 'uploads' || entry.name.toLowerCase() === 'temp_uploads') {
          findings.push(`${relPath}: forbidden runtime upload directory (${entry.name}/) present in packaged output`);
        }
        walk(fullPath);
        continue;
      }
      if (!entry.isFile()) continue;

      scannedFiles += 1;
      const lowerName = entry.name.toLowerCase();
      const ext = path.extname(lowerName);
      const segments = relPath.toLowerCase().split('/');

      if (segments.includes('certs')) {
        findings.push(`${relPath}: file inside forbidden certs/ directory`);
        continue;
      }

      if (lowerName === '.env' || (lowerName.startsWith('.env.') && lowerName !== '.env.example')) {
        findings.push(`${relPath}: environment secret file (.env) detected`);
        continue;
      }

      if (
        FORBIDDEN_BASENAMES.has(lowerName) ||
        lowerName.endsWith('.db') ||
        lowerName.endsWith('.db-wal') ||
        lowerName.endsWith('.db-shm')
      ) {
        findings.push(`${relPath}: forbidden credential or local database file detected`);
        continue;
      }

      const isAllowedPublicCa =
        ALLOWED_PUBLIC_CA_BASENAMES.has(lowerName) &&
        (relPath.includes('certifi/') || relPath.includes('site-packages/'));

      if (FORBIDDEN_EXTENSIONS.has(ext) && !isAllowedPublicCa) {
        findings.push(`${relPath}: forbidden certificate/private-key extension (${ext}) detected`);
        continue;
      }

      try {
        const stat = fs.statSync(fullPath);
        if (stat.size > 0 && stat.size <= TEXT_INSPECTION_MAX_BYTES) {
          if (
            ext === '.crt' ||
            ext === '.cer' ||
            ext === '.txt' ||
            ext === '.cfg' ||
            ext === '.conf' ||
            ext === '.json' ||
            isAllowedPublicCa
          ) {
            const content = fs.readFileSync(fullPath, 'utf-8');
            if (PRIVATE_KEY_HEADER_REGEX.test(content)) {
              findings.push(`${relPath}: embedded PEM private key material detected`);
            }
          }
        }
      } catch {
        // Ignore binary/unreadable entries
      }
    }
  };

  walk(rootDir);
  return { scannedFiles, findings };
}

function verifyBundledDashboard(rootDir) {
  const frontendDir = path.join(rootDir, 'frontend');
  if (!fs.existsSync(frontendDir)) return [];

  const indexPath = path.join(frontendDir, 'dist', 'index.html');
  if (!fs.existsSync(indexPath)) {
    return [`${indexPath}: bundled dashboard entry point is missing`];
  }

  const html = fs.readFileSync(indexPath, 'utf-8');
  if (/(?:src|href)[ ]*=[ ]*["']\/(?:assets|static)\//i.test(html)) {
    return [`${indexPath}: dashboard uses root-absolute asset URLs that do not resolve under Electron file://`];
  }
  return [];
}

function parseArgs(argv) {
  const targets = [];
  let requireTarget = false;
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === '--target' && argv[i + 1]) {
      targets.push(path.resolve(argv[i + 1]));
      i += 1;
    } else if (argv[i] === '--require-target') {
      requireTarget = true;
    }
  }
  return { targets, requireTarget };
}

function main() {
  const { targets, requireTarget } = parseArgs(process.argv.slice(2));
  const pkgPath = path.join(desktopDir, 'package.json');
  const configErrors = validatePackageJsonConfig(pkgPath);

  if (configErrors.length > 0) {
    console.error('[FAIL] Electron packaging security configuration check failed:');
    for (const err of configErrors) {
      console.error(`  - ${err}`);
    }
    process.exit(1);
  }
  console.log('[PASS] desktop-app/package.json packaging exclusion rules verified.');

  const scanTargets =
    targets.length > 0
      ? targets
      : [
          path.join(desktopDir, 'release-builds', 'win-unpacked', 'resources'),
          path.join(desktopDir, 'dist-backend'),
        ];

  let totalScanned = 0;
  const allFindings = [];
  let existingTargets = 0;

  for (const targetDir of scanTargets) {
    if (!fs.existsSync(targetDir)) {
      if (requireTarget) {
        allFindings.push(`${targetDir}: required packaged target directory does not exist`);
      } else {
        console.log(`[SKIP] Packaged directory not present yet: ${targetDir}`);
      }
      continue;
    }
    existingTargets += 1;
    const { scannedFiles, findings } = scanDirectory(targetDir);
    totalScanned += scannedFiles;
    for (const f of findings) {
      allFindings.push(`[${targetDir}] ${f}`);
    }
    for (const f of verifyBundledDashboard(targetDir)) {
      allFindings.push(`[${targetDir}] ${f}`);
    }
  }

  if (allFindings.length > 0) {
    console.error('[FAIL] Forbidden sensitive files detected in desktop packaging output:');
    for (const finding of allFindings) {
      console.error(`  - ${finding}`);
    }
    process.exit(1);
  }

  console.log(
    `[PASS] Desktop packaging security verification passed (${existingTargets} packaged target(s) scanned, ${totalScanned} files checked, 0 forbidden files).`
  );
}

main();
