import { FaceLandmarker, FilesetResolver } from '@mediapipe/tasks-vision';
import type { Face } from './landmarks';

const BASE = import.meta.env.BASE_URL;
const WASM_PATH = `${BASE}mediapipe/wasm`;
const LOCAL_MODEL = `${BASE}models/face_landmarker.task`;
const REMOTE_MODEL =
  'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task';

let landmarkerPromise: Promise<FaceLandmarker> | null = null;

async function fetchModel(): Promise<Uint8Array> {
  // Prefer a local copy (npm run fetch-model); the dev server answers unknown
  // paths with index.html, so check that we really got a binary file.
  try {
    const local = await fetch(LOCAL_MODEL);
    const type = local.headers.get('content-type') ?? '';
    if (local.ok && !type.includes('text/html')) {
      return new Uint8Array(await local.arrayBuffer());
    }
  } catch {
    // fall through to the remote copy
  }
  const remote = await fetch(REMOTE_MODEL);
  if (!remote.ok) throw new Error(`下载人脸模型失败（HTTP ${remote.status}）`);
  return new Uint8Array(await remote.arrayBuffer());
}

export function getLandmarker(): Promise<FaceLandmarker> {
  if (!landmarkerPromise) {
    landmarkerPromise = (async () => {
      let model: Uint8Array;
      try {
        model = await fetchModel();
      } catch (err) {
        throw new Error(
          '人脸模型加载失败。在 frontend 目录运行 npm run fetch-model 下载到本地后刷新页面。' +
            (err instanceof Error ? `（${err.message}）` : ''),
        );
      }
      const fileset = await FilesetResolver.forVisionTasks(WASM_PATH);
      const create = (delegate: 'GPU' | 'CPU') =>
        FaceLandmarker.createFromOptions(fileset, {
          baseOptions: { modelAssetBuffer: model, delegate },
          runningMode: 'IMAGE',
          numFaces: 4,
          minFaceDetectionConfidence: 0.5,
          minFacePresenceConfidence: 0.5,
        });
      try {
        return await create('GPU');
      } catch {
        return await create('CPU');
      }
    })();
    landmarkerPromise.catch(() => {
      landmarkerPromise = null; // allow a retry later
    });
  }
  return landmarkerPromise;
}

/** Detect faces; landmark coordinates are returned in pixels of `source`. */
export async function detectFaces(source: HTMLCanvasElement): Promise<Face[]> {
  const landmarker = await getLandmarker();
  const result = landmarker.detect(source);
  const { width, height } = source;
  return result.faceLandmarks
    .filter((list) => list.length >= 468)
    .map((list) => ({ points: list.map((p) => ({ x: p.x * width, y: p.y * height })) }));
}
