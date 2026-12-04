import type { Face } from '../landmarks';
import { buildSkinMask } from './mask';
import { computeWarpControls, smoothingStep } from './controls';
import type { BeautyParams } from './params';
import { BILATERAL, COMPOSITE, VERTEX, WARP } from './shaders';

type GL = WebGLRenderingContext | WebGL2RenderingContext;

type Program = {
  program: WebGLProgram;
  uniforms: Map<string, WebGLUniformLocation | null>;
  aPos: number;
};

type Target = { texture: WebGLTexture; framebuffer: WebGLFramebuffer };

type Uniform =
  | { kind: 'i'; v: number }
  | { kind: 'f'; v: number }
  | { kind: '2f'; v: [number, number] }
  | { kind: '1fv'; v: Float32Array }
  | { kind: '4fv'; v: Float32Array };

const int = (v: number): Uniform => ({ kind: 'i', v });
const float = (v: number): Uniform => ({ kind: 'f', v });
const vec2 = (x: number, y: number): Uniform => ({ kind: '2f', v: [x, y] });
const floats = (v: Float32Array): Uniform => ({ kind: '1fv', v });
const vec4s = (v: Float32Array): Uniform => ({ kind: '4fv', v });

function compile(gl: GL, type: number, source: string): WebGLShader {
  const shader = gl.createShader(type);
  if (!shader) throw new Error('createShader failed');
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(shader);
    gl.deleteShader(shader);
    throw new Error(`着色器编译失败：${log}`);
  }
  return shader;
}

function link(gl: GL, fragment: string): Program {
  const program = gl.createProgram();
  if (!program) throw new Error('createProgram failed');
  gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERTEX));
  gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, fragment));
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    throw new Error(`着色器链接失败：${gl.getProgramInfoLog(program)}`);
  }
  return { program, uniforms: new Map(), aPos: gl.getAttribLocation(program, 'a_pos') };
}

/**
 * GPU beauty pipeline for one photo:
 *   photo ─▶ bilateral (horizontal) ─▶ bilateral (vertical) ─▶ composite ─▶ warp ─▶ canvas
 * The bilateral passes are cached; slider changes only re-run composite + warp.
 */
export class BeautyRenderer {
  readonly canvas: HTMLCanvasElement;
  readonly maxTextureSize: number;
  private gl: GL;
  private quad: WebGLBuffer;
  private bilateral: Program;
  private composite: Program;
  private warp: Program;
  private source: WebGLTexture;
  private mask: WebGLTexture;
  private targets: Target[] = [];
  private width = 0;
  private height = 0;
  private faces: Face[] = [];
  private step = 1;
  private smoothDirty = true;

  constructor(canvas: HTMLCanvasElement = document.createElement('canvas')) {
    this.canvas = canvas;
    const options: WebGLContextAttributes = {
      alpha: false,
      antialias: false,
      depth: false,
      premultipliedAlpha: false,
      preserveDrawingBuffer: true,
    };
    const gl = (canvas.getContext('webgl2', options) ?? canvas.getContext('webgl', options)) as GL | null;
    if (!gl) throw new Error('这个浏览器不支持 WebGL，无法使用美颜');
    this.gl = gl;
    this.maxTextureSize = gl.getParameter(gl.MAX_TEXTURE_SIZE) as number;

    this.bilateral = link(gl, BILATERAL);
    this.composite = link(gl, COMPOSITE);
    this.warp = link(gl, WARP);

    const quad = gl.createBuffer();
    if (!quad) throw new Error('createBuffer failed');
    this.quad = quad;
    gl.bindBuffer(gl.ARRAY_BUFFER, quad);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);

    this.source = this.createTexture();
    this.mask = this.createTexture();
    this.uploadBlackMask();
  }

  get size() {
    return { width: this.width, height: this.height };
  }

  /** Load a new photo. Call setFaces() afterwards when landmarks are known. */
  setImage(image: HTMLCanvasElement): void {
    const gl = this.gl;
    if (image.width > this.maxTextureSize || image.height > this.maxTextureSize) {
      throw new Error(`图片太大（显卡最大支持 ${this.maxTextureSize}px）`);
    }
    this.width = image.width;
    this.height = image.height;
    this.canvas.width = image.width;
    this.canvas.height = image.height;

    gl.bindTexture(gl.TEXTURE_2D, this.source);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);

    for (const t of this.targets) {
      gl.deleteTexture(t.texture);
      gl.deleteFramebuffer(t.framebuffer);
    }
    this.targets = [0, 1, 2].map(() => this.createTarget(image.width, image.height));
    this.faces = [];
    this.uploadBlackMask();
    this.smoothDirty = true;
  }

  setFaces(faces: Face[]): void {
    const gl = this.gl;
    this.faces = faces;
    this.step = smoothingStep(faces);
    const maskCanvas = buildSkinMask(faces, this.width, this.height);
    gl.bindTexture(gl.TEXTURE_2D, this.mask);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, maskCanvas);
    this.smoothDirty = true;
  }

  render(params: BeautyParams): void {
    if (!this.width) return;
    const [h, v, mixed] = this.targets;
    const texel = vec2(1 / this.width, 1 / this.height);

    if (this.smoothDirty) {
      const sigma = float(0.11);
      this.pass(this.bilateral, h.framebuffer, false, [this.source, this.mask], {
        u_tex: int(0),
        u_mask: int(1),
        u_texel: texel,
        u_dir: vec2(this.step, 0),
        u_sigmaR: sigma,
      });
      this.pass(this.bilateral, v.framebuffer, false, [h.texture, this.mask], {
        u_tex: int(0),
        u_mask: int(1),
        u_texel: texel,
        u_dir: vec2(0, this.step),
        u_sigmaR: sigma,
      });
      this.smoothDirty = false;
    }

    this.pass(this.composite, mixed.framebuffer, false, [this.source, v.texture, this.mask], {
      u_orig: int(0),
      u_smooth: int(1),
      u_mask: int(2),
      u_texel: texel,
      u_smooth_amt: float(params.smooth / 100),
      u_keep_texture: float(0.28),
      u_whiten: float(params.whiten / 100),
      u_rosy: float(params.rosy / 100),
      u_sharpen: float(params.sharpen / 100),
    });

    const controls = computeWarpControls(this.faces, params);
    this.pass(this.warp, null, true, [mixed.texture], {
      u_tex: int(0),
      u_size: vec2(this.width, this.height),
      'u_slim[0]': vec4s(controls.slim),
      'u_slim_r[0]': floats(controls.slimRadius),
      u_slim_count: int(controls.slimCount),
      'u_eyes[0]': vec4s(controls.eyes),
      u_eye_count: int(controls.eyeCount),
    });
  }

  dispose(): void {
    const gl = this.gl;
    for (const t of this.targets) {
      gl.deleteTexture(t.texture);
      gl.deleteFramebuffer(t.framebuffer);
    }
    gl.deleteTexture(this.source);
    gl.deleteTexture(this.mask);
    gl.getExtension('WEBGL_lose_context')?.loseContext();
  }

  // ---------------------------------------------------------------- helpers
  private createTexture(): WebGLTexture {
    const gl = this.gl;
    const texture = gl.createTexture();
    if (!texture) throw new Error('createTexture failed');
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    return texture;
  }

  private createTarget(width: number, height: number): Target {
    const gl = this.gl;
    const texture = this.createTexture();
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, width, height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    const framebuffer = gl.createFramebuffer();
    if (!framebuffer) throw new Error('createFramebuffer failed');
    gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    return { texture, framebuffer };
  }

  private uploadBlackMask(): void {
    const gl = this.gl;
    gl.bindTexture(gl.TEXTURE_2D, this.mask);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([0, 0, 0, 255]));
  }

  private uniform(p: Program, name: string): WebGLUniformLocation | null {
    if (!p.uniforms.has(name)) p.uniforms.set(name, this.gl.getUniformLocation(p.program, name));
    return p.uniforms.get(name) ?? null;
  }

  private pass(
    p: Program,
    framebuffer: WebGLFramebuffer | null,
    flipY: boolean,
    textures: WebGLTexture[],
    uniforms: Record<string, Uniform>,
  ): void {
    const gl = this.gl;
    gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
    gl.viewport(0, 0, this.width, this.height);
    gl.useProgram(p.program);

    textures.forEach((texture, unit) => {
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, texture);
    });

    gl.uniform1f(this.uniform(p, 'u_flipY'), flipY ? 1 : 0);
    for (const [name, u] of Object.entries(uniforms)) {
      const loc = this.uniform(p, name);
      if (loc === null) continue; // optimised away by the compiler
      switch (u.kind) {
        case 'i':
          gl.uniform1i(loc, u.v);
          break;
        case 'f':
          gl.uniform1f(loc, u.v);
          break;
        case '2f':
          gl.uniform2f(loc, u.v[0], u.v[1]);
          break;
        case '1fv':
          gl.uniform1fv(loc, u.v);
          break;
        case '4fv':
          gl.uniform4fv(loc, u.v);
          break;
      }
    }

    gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
    gl.enableVertexAttribArray(p.aPos);
    gl.vertexAttribPointer(p.aPos, 2, gl.FLOAT, false, 0, 0);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }
}
