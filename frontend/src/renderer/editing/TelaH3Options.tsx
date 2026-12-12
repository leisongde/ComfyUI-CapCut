import { useMemo } from 'react'

type Values = Record<string, unknown>
type Update = (name: string, value: unknown) => void

export const TELA_H3_DEFAULTS: Record<string, unknown> = {
  tela_mode: 'beginner',
  tela_preset: 'lightx2v8',
  tela_checkpoint: 'auto',
  tela_text_encoder: 'auto',
  tela_quant: 'auto',
  tela_lora: 'auto',
  tela_lora_strength: 1,
  tela_dwd_adapter: 'none',
  tela_pi_decode: 'dwd',
  tela_sampler: 'euler',
  tela_steps: 8,
  tela_cfg: 1,
  tela_shift: '6/3',
  tela_vram_budget: 'auto',
  tela_window_mode: 'auto',
  tela_window_frames: 141,
  tela_window_overlap: 39,
  tela_window_blend: 'auto',
  tela_window_rope: 'local',
  tela_refine_enabled: false,
  tela_refine_checkpoint: 'same',
  tela_refine_lora: 'auto',
  tela_refine_megapixels: 1.0
}

type TelaH3OptionsProps = {
  values: Values
  update: Update
  role: 'fl2va' | 'ref2va'
}

const checkpoints = {
  fl2va: [
    ['auto', '自动匹配'],
    ['minimax-h3-fl2va-int4.safetensors', 'MiniMax H3 FL2VA INT4'],
    ['minimax_h3_fl2va_pruned_int8_convrot.safetensors', 'MiniMax H3 FL2VA INT8'],
    ['MiniMax_H3_FL2VA_pruned_nvfp4.safetensors', 'MiniMax H3 FL2VA NVFP4']
  ],
  ref2va: [
    ['auto', '自动匹配'],
    ['minimax-h3-ref2va-int4.safetensors', 'MiniMax H3 Ref2VA INT4'],
    ['minimax_h3_ref2va_pruned_int8_convrot.safetensors', 'MiniMax H3 Ref2VA INT8'],
    ['Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors', 'MiniMax H3 Ref2VA INT8 Singularity'],
    ['MiniMax_H3_Ref2VA_pruned_nvfp4.safetensors', 'MiniMax H3 Ref2VA NVFP4']
  ]
} as const

const refineCheckpoints = [
  ['same', '沿用一采主模型'],
  ...checkpoints.fl2va,
  ...checkpoints.ref2va.slice(1)
] as const

const turbo4Lora = 'minimax_h3_fl2v_turbo_4step_v1.0_768p_comfyui_bf16.safetensors'

const loras = {
  fl2va: [
    ['auto', '自动匹配'],
    ['none', '不使用 LoRA'],
    ['minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors', 'MiniMax FL2V Turbo 8步'],
    [turbo4Lora, 'MiniMax FL2V Turbo 4步'],
    ['pika_h3_flex_fl2va_v1_bf16.safetensors', 'Pika H3 Flex FL2VA']
  ],
  ref2va: [
    ['auto', '自动匹配'],
    ['none', '不使用 LoRA'],
    ['minimax_h3_ref2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors', 'MiniMax Ref2V Turbo 8步'],
    ['pika_h3_flex_ref2va_v1_bf16.safetensors', 'Pika H3 Flex Ref2VA']
  ]
} as const

const refineLoras = [
  ['auto', '推荐 · MiniMax FL2V Turbo 4步'],
  ...loras.fl2va.slice(1).filter(([value]) => value !== turbo4Lora),
  ...loras.ref2va.slice(2)
] as const

const piH3Adapter = 'pi_h3_1_5_4step_dwd_adapter_int8_convrot.safetensors'

const presets = [
  { id: 'lightx2v8', title: 'LightX2V 8步', badge: '首推', description: 'FL2VA 主力极速方案', sampler: 'euler', steps: 8, shift: '6/3', lora: 'lightx2v8', dwdAdapter: 'none' },
  { id: 'pika6', title: 'Pika Flex 6步', badge: '极速', description: '抽卡 / 图生极速', sampler: 'lcm', steps: 6, shift: '6/3', lora: 'pika6', dwdAdapter: 'none' },
  { id: 'native15', title: '原生 15步', badge: '口碑', description: '无 LoRA 电影质感', sampler: 'euler', steps: 15, shift: '6/3', lora: 'none', dwdAdapter: 'none' },
  { id: 'native25', title: '原生 25步', badge: '满血', description: 'TeaCache 满血画质', sampler: 'euler', steps: 25, shift: '6/3', lora: 'none', dwdAdapter: 'none' },
  { id: 'pih34', title: 'pi-H3 4步', badge: '4步', description: '支持 DWD 直出和 Video VAE 分窗', sampler: 'euler', steps: 4, shift: '12/3', lora: 'none', dwdAdapter: piH3Adapter }
] as const

const defaultCheckpoint = (role: 'fl2va' | 'ref2va', preset: string) => {
  if (preset === 'pih34') return role === 'ref2va'
    ? 'minimax_h3_ref2va_pruned_int8_convrot.safetensors'
    : 'minimax_h3_fl2va_pruned_int8_convrot.safetensors'
  return role === 'ref2va'
    ? 'minimax-h3-ref2va-int4.safetensors'
    : 'minimax-h3-fl2va-int4.safetensors'
}

const presetLora = (role: 'fl2va' | 'ref2va', preset: string) => {
  if (preset === 'pika6') return role === 'ref2va' ? 'pika_h3_flex_ref2va_v1_bf16.safetensors' : 'pika_h3_flex_fl2va_v1_bf16.safetensors'
  if (preset === 'lightx2v8') return role === 'ref2va' ? 'minimax_h3_ref2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors' : 'minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors'
  return 'none'
}

function optionList(options: readonly (readonly [string, string])[]) {
  return options.map(([value, label]) => <option key={value} value={value}>{label}</option>)
}

export function TelaH3Options({ values, update, role }: TelaH3OptionsProps) {
  const backend = String(values.backend ?? 'comfyui')
  const mode = String(values.tela_mode ?? 'beginner')
  const preset = String(values.tela_preset ?? 'lightx2v8')
  const presetInfo = useMemo(() => presets.find(item => item.id === preset) ?? presets[0], [preset])
  const refineEnabled = values.tela_refine_enabled === true || String(values.tela_refine_enabled ?? 'false') === 'true'
  if (backend !== 'tela') return null

  const dwdAdapterValue = mode === 'beginner' && preset === 'pih34'
    ? piH3Adapter
    : String(values.tela_dwd_adapter ?? 'none')
  const piAdapterSelected = dwdAdapterValue === piH3Adapter
  const piVaeEnabled = piAdapterSelected && values.tela_pi_decode === 'vae'
  const dwdEnabled = !piVaeEnabled && !['', 'none', 'auto'].includes(dwdAdapterValue)
  const cfgLocksWindow = mode === 'pro' && Number(values.tela_cfg ?? 1) > 1
  const windowMode = String(values.tela_window_mode ?? 'auto')
  const windowLocked = dwdEnabled || cfgLocksWindow
  const requestedCheckpoint = String(values.tela_checkpoint ?? 'auto')
  const checkpointValue = piVaeEnabled && (mode === 'beginner' || /int4|w4a[48]|nvfp4/i.test(requestedCheckpoint))
    ? defaultCheckpoint(role, 'pih34')
    : mode === 'beginner' && requestedCheckpoint === 'auto' ? defaultCheckpoint(role, preset) : requestedCheckpoint
  const textEncoderValue = mode === 'beginner' && String(values.tela_text_encoder ?? 'auto') === 'auto'
    ? 'qwen3vl_32b_minimax_h3_int8_convrot.safetensors'
    : String(values.tela_text_encoder ?? 'auto')
  const quantValue = mode === 'beginner' && String(values.tela_quant ?? 'auto') === 'auto'
    ? checkpointValue.toLowerCase().includes('int4') ? 'w4a8' : checkpointValue.toLowerCase().includes('nvfp4') ? 'nvfp4' : 'int8'
    : String(values.tela_quant ?? 'auto')
  const loraValue = mode === 'beginner' && String(values.tela_lora ?? 'auto') === 'auto'
    ? presetLora(role, preset)
    : String(values.tela_lora ?? 'auto')
  const samplerValue = piVaeEnabled ? 'piflow' : String(values.tela_sampler ?? 'euler')
  const setPreset = (id: string) => {
    const selected = presets.find(item => item.id === id) ?? presets[0]
    update('tela_mode', 'beginner')
    update('tela_preset', selected.id)
    update('tela_checkpoint', 'auto')
    update('tela_sampler', selected.sampler)
    update('tela_steps', selected.steps)
    update('tela_shift', selected.shift)
    update('tela_lora', 'auto')
    update('tela_dwd_adapter', selected.dwdAdapter)
    update('tela_cfg', 1)
    update('tela_quant', 'auto')
  }

  return <section className="tela-h3-options">
    <div className="tela-h3-header">
      <div>
        <strong>Tela H3 生成配置</strong>
        <small>{role === 'ref2va' ? 'Ref2VA 参考视频底座' : 'FL2VA 图像 / 首尾帧底座'}</small>
      </div>
      <div className="tela-h3-mode-switch" role="group" aria-label="Tela H3 模式">
        <button type="button" className={mode === 'beginner' ? 'active' : ''} onClick={() => update('tela_mode', 'beginner')}>新手模式</button>
        <button type="button" className={mode === 'pro' ? 'active' : ''} onClick={() => update('tela_mode', 'pro')}>专业模式</button>
      </div>
    </div>

    {mode === 'beginner' && <>
      <div className="tela-h3-preset-grid">
        {presets.map(item => <button key={item.id} type="button" className={`tela-h3-preset ${preset === item.id ? 'active' : ''}`} onClick={() => setPreset(item.id)}>
          <span className="tela-h3-preset-title">{item.title}<em>{item.badge}</em></span>
          <small>{item.description}</small>
        </button>)}
      </div>
      <div className="tela-h3-summary">当前配方 · {presetInfo.title} · {presetInfo.steps} 步 {(piVaeEnabled ? samplerValue : presetInfo.sampler).toUpperCase()} · CFG 1.0</div>
      <small className="tela-h3-help">新手模式的一采参数由配方决定，切换专业模式可手动调整一采。</small>
    </>}

    <fieldset className="tela-h3-config-fields" disabled={mode === 'beginner'}>
      <div className="tela-h3-pro-grid">
        <label>DiT 主模型<select value={checkpointValue} onChange={event => update('tela_checkpoint', event.target.value)}>{optionList(piVaeEnabled ? checkpoints[role].filter(([name]) => name === 'auto' || name.toLowerCase().includes('int8')) : checkpoints[role])}</select></label>
        <label>文本编码器<select value={textEncoderValue} onChange={event => update('tela_text_encoder', event.target.value)}>{optionList([['auto', '自动匹配'], ['qwen3vl_32b_minimax_h3_int8_convrot.safetensors', 'Qwen3-VL 32B INT8']])}</select></label>
        <label>量化<select disabled={piVaeEnabled} value={piVaeEnabled ? 'int8' : quantValue} onChange={event => update('tela_quant', event.target.value)}>{optionList([['auto', '自动'], ['int8', 'INT8'], ['w4a8', 'W4A8'], ['nvfp4', 'NVFP4']])}</select></label>
        <label>LoRA<select disabled={piVaeEnabled} value={piVaeEnabled ? 'none' : loraValue} onChange={event => update('tela_lora', event.target.value)}>{optionList(loras[role])}</select></label>
        <label>LoRA 强度<input disabled={piVaeEnabled} type="number" min={0} max={2} step={0.1} value={String(values.tela_lora_strength ?? 1)} onChange={event => update('tela_lora_strength', event.target.value)} /></label>
        <label>pi-H3 适配器<select value={dwdAdapterValue} onChange={event => update('tela_dwd_adapter', event.target.value)}>{optionList([['none', '不使用'], [piH3Adapter, 'pi-H3 1.5 4步']])}</select></label>
        <label>采样器<select disabled={piVaeEnabled} value={samplerValue} onChange={event => update('tela_sampler', event.target.value)}>{optionList([['euler', 'Euler'], ['lcm', 'LCM'], ['piflow', 'PiFlow'], ['euler_ancestral', 'Euler Ancestral'], ['dpmpp_2m', 'DPM++ 2M']])}</select></label>
        <label>步数<input type="number" min={1} max={50} value={String(values.tela_steps ?? 8)} onChange={event => update('tela_steps', event.target.value)} /></label>
        <label>CFG<input type="number" min={0} max={20} step={0.1} value={String(values.tela_cfg ?? 1)} onChange={event => update('tela_cfg', event.target.value)} /></label>
        <label>Shift<input type="text" value={String(values.tela_shift ?? '6/3')} placeholder="例如 6/3" onChange={event => update('tela_shift', event.target.value)} /></label>
        <label>显存预算<select value={String(values.tela_vram_budget ?? 'auto')} onChange={event => update('tela_vram_budget', event.target.value)}>{optionList([['auto', '自动'], ['6gb', '6 GB'], ['8gb', '8 GB'], ['12gb', '12 GB'], ['16gb', '16 GB'], ['24gb', '24 GB']])}</select></label>

      </div>
    </fieldset>

    <section className="tela-h3-refine" aria-label="Tela 长视频分窗">
      <div className="tela-h3-refine-grid">
        {piAdapterSelected && <label>pi-H3 解码方式<select value={piVaeEnabled ? 'vae' : 'dwd'} onChange={event => update('tela_pi_decode', event.target.value)}>{optionList([['dwd', 'DWD（整段直出）'], ['vae', 'Video VAE（支持分窗）']])}</select></label>}
        <label>长视频分窗模式（MultiDiffusion）<select disabled={windowLocked} value={windowLocked ? 'off' : windowMode} onChange={event => update('tela_window_mode', event.target.value)}>{optionList([['auto', '智能（按 || 分窗）'], ['off', '强制整段直出'], ['manual', '手动分窗']])}</select></label>
        <label>窗口融合<select disabled={windowLocked || windowMode === 'off'} value={String(values.tela_window_blend ?? 'auto')} onChange={event => update('tela_window_blend', event.target.value)}>{optionList([['auto', '自动'], ['average', '平均融合'], ['pin', '固定重叠'], ['warmup', 'Warmup']])}</select></label>
        <label>窗口 RoPE<select disabled={windowLocked || windowMode === 'off'} value={String(values.tela_window_rope ?? 'local')} onChange={event => update('tela_window_rope', event.target.value)}>{optionList([['local', 'local'], ['global', 'global']])}</select></label>
        {!windowLocked && windowMode === 'manual' && <>
          <label>窗口帧数<input type="number" min={73} step={1} value={String(values.tela_window_frames === 0 ? 141 : values.tela_window_frames ?? 141)} onChange={event => update('tela_window_frames', event.target.value)} /></label>
          <label>重叠帧数<input type="number" min={22} step={1} value={String(values.tela_window_overlap === 0 ? 39 : values.tela_window_overlap ?? 39)} onChange={event => update('tela_window_overlap', event.target.value)} /></label>
        </>}
      </div>
      {dwdEnabled && <small className="tela-h3-help">DWD 仅支持整段直出。{piAdapterSelected && '需要分窗时，将解码方式切换为 Video VAE。'}</small>}
      {cfgLocksWindow && <small className="tela-h3-help">将 CFG 调为 1 即可使用分窗。</small>}
      {!windowLocked && windowMode === 'auto' && <small className="tela-h3-help">在提示词中用 || 分隔每段画面。人物替换和动作迁移会按视频长度判断是否分窗。</small>}
    </section>

    <section className="tela-h3-refine" aria-label="Tela 二采">
      <div className="tela-h3-refine-header">
        <div>
          <strong>Tela 原生放大与二采</strong>
          <small>以一采视频为画布，执行 4 步低去噪重采样</small>
        </div>
        <label className="tela-h3-refine-toggle">
          <input type="checkbox" checked={refineEnabled} onChange={event => update('tela_refine_enabled', event.target.checked)} />
          启用二采
        </label>
      </div>
      <div className="tela-h3-refine-grid">
        <label>二采主模型<select disabled={!refineEnabled} value={String(values.tela_refine_checkpoint ?? 'same')} onChange={event => update('tela_refine_checkpoint', event.target.value)}>{optionList(refineCheckpoints)}</select></label>
        <label>二采 LoRA<select disabled={!refineEnabled} value={String(values.tela_refine_lora ?? 'auto')} onChange={event => update('tela_refine_lora', event.target.value)}>{optionList(refineLoras)}</select></label>
        <label>二采目标分辨率（MP）<input type="number" min={0.01} max={4} step={0.01} disabled={!refineEnabled} value={String(values.tela_refine_megapixels ?? 1)} onChange={event => update('tela_refine_megapixels', event.target.value)} /></label>
        <div className="tela-h3-refine-fixed"><span>固定参数</span><small>Euler · 4 步 · 去噪 0.2</small></div>
      </div>
      <small className="tela-h3-help">{refineEnabled ? '目标 MP 小于一采输出时，Tela 会保持一采尺寸。' : '勾选「启用二采」后，可选择主模型和 LoRA。'}</small>
    </section>
  </section>
}
