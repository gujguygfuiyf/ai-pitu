// Download the MediaPipe face landmark model into public/models/ so the app
// works offline and in networks where Google Cloud Storage is blocked.
//   npm run fetch-model
import { existsSync, mkdirSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const URL_ =
  'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task';
const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const dest = join(root, 'public', 'models', 'face_landmarker.task');

if (existsSync(dest) && statSync(dest).size > 1_000_000) {
  console.log(`already downloaded: ${dest}`);
  process.exit(0);
}

console.log(`downloading ${URL_}`);
try {
  const resp = await fetch(URL_);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const data = Buffer.from(await resp.arrayBuffer());
  mkdirSync(dirname(dest), { recursive: true });
  writeFileSync(dest, data);
  console.log(`saved ${(data.length / 1e6).toFixed(1)} MB to ${dest}`);
} catch (err) {
  console.error(`download failed: ${err.message}`);
  console.error('Open the URL above in a browser and save the file as public/models/face_landmarker.task');
  process.exit(1);
}
