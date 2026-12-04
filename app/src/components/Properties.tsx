// 우측 속성 패널 384px — **두 구획으로 나뉜다** (D2 확정 스펙 1.5·7.4, 이슈 #27).
//
// 볼륨은 장면 속성이 아니라 `project.json`의 프로젝트 전역 값이다. 역할 표시 밑에 두면 "이
// 장면의 볼륨"으로 읽힌다. 장면에 따라 달라질 수 있는 것은 길이·자막 문구다.
//
// **장면 길이 편집이 #82에서, 트랙 볼륨이 #81에서, 자막 문구가 #83에서 들어왔다.** 자막 스타일·
// 배경·텍스트 오버레이 컨트롤은 D1 렌더러와 함께 사라졌다 (#177).

import { useEffect, useState, type ReactNode } from 'react'

import {
  voiceVolume,
  type Project, type Scene
} from '../protocol'
import { cutsNarration, FIXED_DURATION_ROLES, narrationLength, seconds } from '../scenes'
import { Icon } from './Icon'
import { Notice } from './Notice'
import { StaleCard } from './Stale'

export function Properties ({
  project, scene, index, runDir, captionEdited, audioStale, locked,
  onDuration, onCaption, onRevertCaption, onVolume
}: {
  project: Project
  scene: Scene | null
  index: number | null
  runDir: string
  /** 고른 장면의 자막 문구가 고쳐졌는가 (#83). 계산된 값이고 파일에 적지 않는다. */
  captionEdited: boolean
  /** 고른 장면이 속한 문제의 낭독이 낡았는가 (#83). **S2에서는 읽기 전용이다.** */
  audioStale: boolean
  /** 장면 길이 조정 (#82). `null`이면 읽기 전용 표시만 남는다. */
  onDuration: ((scene: Scene, duration: number) => void) | null
  /** 자막 문구 편집 (#83). 빈 값은 올리지 않는다 — 되돌리는 것은 `onRevertCaption`이다. */
  onCaption: (scene: Scene, text: string) => void
  onRevertCaption: (scene: Scene) => void
  /** 트랙 볼륨 (#81). 받는 값은 눈금이 아니라 **선형 게인**이다. */
  onVolume: (track: 'voice_volume' | 'sfx_volume', gain: number) => void
  /**
   * 렌더가 도는 중인가 (#30). **표시일 뿐이고 판정은 `App.patchProject`에 있다** — 화면에서만
   * 막으면 스모크와 메뉴가 그 잠금을 지나간다 (확정 스펙 3.3).
   */
  locked: boolean
}) {
  return (
    <aside
      className={`panel panel--properties${locked ? ' panel--locked' : ''}`}
      data-testid="properties"
      data-locked={locked}
    >
      <div className="panel__head">
        <span className="t-heading">속성</span>
      </div>
      <div className="panel__scroll">
        <Section title="장면" hint="선택한 장면에만 적용된다" testid="properties-scene">
          {scene && index !== null
            ? (
              <SceneFields
                scene={scene}
                index={index}
                captionEdited={captionEdited}
                audioStale={audioStale}
                onDuration={onDuration}
                onCaption={onCaption}
                onRevertCaption={onRevertCaption}
              />
              )
            : <div className="t-caption">왼쪽에서 장면을 고른다.</div>}
        </Section>

        {/* **전역임을 머리글이 말한다.** 구획을 나누기만 하고 이름을 붙이지 않으면 경계가
            보이지 않는다 (확정 스펙 1.5). */}
        <Section title="프로젝트 전체" hint="모든 장면에 함께 적용된다" testid="properties-project">
          {/* 볼륨 둘도 전역이다 (#81, 확정 스펙 1.5) — 장면마다 다를 수 있는 것은 길이뿐이다. */}
          <VolumeField
            label="낭독 볼륨"
            testid="voice"
            gain={voiceVolume(project)}
            onChange={(gain) => onVolume('voice_volume', gain)}
          />
          <VolumeField
            label="효과음 볼륨"
            testid="sfx"
            gain={project.audio.sfx_volume}
            onChange={(gain) => onVolume('sfx_volume', gain)}
            zeroHint="효과음 없이 렌더한다"
          />
          <Field label="낭독 트랙" value={project.audio.voice ?? '(없음)'} />
          <Field label="영상 규격" value={`${project.render.width}x${project.render.height} · ${project.render.fps}fps`} />
          <Field label="출력 파일" value={project.render.output} />
          <Field label="cta 문구" value={`${project.render.cta_punch} / ${project.render.cta_tail}`} />
          <Field label="타입" value={project.type} />
          <Field label="run 디렉터리" value={runDir} />
        </Section>
      </div>
    </aside>
  )
}

function SceneFields ({
  scene, index, captionEdited, audioStale,
  onDuration, onCaption, onRevertCaption
}: {
  scene: Scene
  index: number
  captionEdited: boolean
  audioStale: boolean
  onDuration: ((scene: Scene, duration: number) => void) | null
  onCaption: (scene: Scene, text: string) => void
  onRevertCaption: (scene: Scene) => void
}) {
  // **`countdown`은 고칠 수 없다.** `duration`이 `seconds`와 같아야 하고 그 값은 콘텐츠
  // 필드라 문제 편집(#28)이 소유한다 (확정 스펙 7.1). 값은 보이지만 컨트롤이 없다.
  const fixed = FIXED_DURATION_ROLES.includes(scene.role)
  return (
    <>
      {/* **낡음 표시가 편집 칸보다 먼저다** (확정 스펙 3.2의 `flagged` 카드와 같은 자리) —
          무엇이 낡았는지 모른 채 타이핑하게 두지 않는다. 둘이 함께 걸릴 수 있다. */}
      {captionEdited && (
        <StaleCard kind="captions">
          {/* **동작은 #77의 몫이다.** 자리와 상태까지가 이 이슈이고, 누를 수 없는 버튼이
              "여기서 하게 될 일"을 말한다 — 없으면 다음 사람이 다른 자리에 만든다. */}
          <div className="stale-card__actions">
            <button type="button" className="button" data-testid="regenerate-captions" disabled>
              <Icon name="refresh" />
              자막 재생성
            </button>
            <span className="t-caption">재생성은 다음 단계(#77)에서 들어온다.</span>
          </div>
        </StaleCard>
      )}
      {/* **S2에서는 읽기 전용이다** — 재생성은 문제 편집에서 한다 (확정 스펙 7.3). */}
      {audioStale && <StaleCard kind="audio" />}

      {/* **장면 구획 최상단이다** (확정 스펙 7.3). 고치는 칸이 읽는 값보다 앞에 온다. */}
      {scene.text !== undefined && (
        <CaptionField
          scene={scene}
          edited={captionEdited}
          onCaption={onCaption}
          onRevert={onRevertCaption}
        />
      )}

      <Field label="번호" value={String(index)} />
      <Field label="역할" value={scene.role} />
      {onDuration && !fixed
        ? <DurationField scene={scene} onDuration={onDuration} />
        : <Field label="길이" value={seconds(scene.duration)} />}
      {scene.kicker !== undefined && <Field label="라벨" value={scene.kicker} prose />}
      {/* **상단 문구는 열지 않는다** — 한 문제의 세 장면이 같은 값을 공유하므로 한 장면에서
          고치면 나머지가 갈린다. 열려면 문제 단위 편집이라 S3의 몫이다 (확정 스펙 7.3). */}
      {scene.heading !== undefined && <Field label="상단 문구" value={scene.heading} prose />}
      {/* 해설도 콘텐츠 필드라 문제 편집(#28)이 소유한다. */}
      {scene.caption !== undefined && <Field label="자막" value={scene.caption} prose />}
      {scene.seconds !== undefined && <Field label="세는 초" value={String(scene.seconds)} />}
      {scene.sfx !== undefined && <Field label="효과음" value={scene.sfx} />}
      {/* 세그먼트는 **장면 인덱스로** 매긴다 — 역할 이름이 아니다 (확정 스펙 1.3). */}
      {scene.audio !== undefined && <Field label="낭독 오디오" value={scene.audio} />}
      {scene.audio_duration !== undefined && (
        <Field label="낭독 길이" value={seconds(scene.audio_duration)} />
      )}
    </>
  )
}

/**
 * 자막 문구 편집 (#83).
 *
 * **장면의 `text` 한 칸이다** (확정 스펙 7.3). 값이 사는 자리는 `project.json`의
 * `render.scene_overrides`이고 `scenes.json`은 그대로다 — `captions.srt`가 낡는 것이 그
 * 결과이고, 그것을 다시 만드는 것은 재생성(#77)이다.
 *
 * **빈 문구를 올리지 않는다.** 스키마가 빈 문자열을 거부하므로(`text()`의 `allow_empty`)
 * 올리면 저장 전체가 실패한다 — 지우는 동안 직전 값이 적용된 채로 남고, 원래 문구로 돌아가는
 * 길은 되돌리기 버튼이다. 비운 상태를 `danger`로 그리는 것은 값이 적용되지 않았다는 뜻이고
 * (확정 스펙 4장) 값이 적용되는 `warn`(짧은 장면 길이)과 갈린다.
 */
function CaptionField ({ scene, edited, onCaption, onRevert }: {
  scene: Scene
  edited: boolean
  onCaption: (scene: Scene, text: string) => void
  onRevert: (scene: Scene) => void
}) {
  const current = scene.text ?? ''
  const [draft, setDraft] = useState(current)
  // 값이 밖에서 바뀌면(장면 이동, 되돌리기) 입력이 따라간다. 같은 값을 가리키는 동안은
  // 입력한 글자를 그대로 둔다 (`DurationField`와 같은 이유다).
  useEffect(() => {
    setDraft((typed) => (typed === current ? typed : current))
  }, [current, scene.role, scene.question_id])

  const blank = draft.trim() === ''
  return (
    <div className="capfield" data-control="자막 문구">
      <div className="capfield__head">
        <span className="t-label">자막 문구</span>
        {edited && (
          <button
            type="button"
            className="button button--quiet"
            data-testid="revert-caption"
            onClick={() => onRevert(scene)}
          >
            되돌리기
          </button>
        )}
      </div>
      <textarea
        className={`input input--area${blank ? ' input--danger' : ''}`}
        data-testid="input-자막 문구"
        rows={3}
        value={draft}
        onChange={(event) => {
          setDraft(event.target.value)
          if (event.target.value.trim() !== '') onCaption(scene, event.target.value)
        }}
      />
      <div className="t-caption">
        {blank
          ? '비운 값은 적용되지 않는다. 원래 문구로 돌아가려면 되돌리기를 누른다.'
          : '자막·번인 문구만 바뀌고 낭독 음성은 그대로다.'}
      </div>
    </div>
  )
}

/**
 * 장면 길이 입력 (#82).
 *
 * **낭독보다 짧아도 값을 받는다** — 경고하고 사람이 결정한다 (확정 스펙 4장: `warn`은 값이
 * 적용되는 경고이고, 값을 되돌리는 것은 `danger`다). 그래서 이 값은 `scenes.json`에 쓸 수
 * 없다 — `validate_scenes_final`이 거부한다 (PRD 14.1).
 *
 * 입력 중인 문자열을 따로 든다. `"3."`이나 빈 문자열을 프로젝트에 올리면 스키마를 어긴 상태로
 * 저장을 누를 수 있게 되고, 그때 실패하는 것은 저장 전체다 (`NumberInput`과 같은 이유다).
 */
function DurationField ({ scene, onDuration }: {
  scene: Scene
  onDuration: (scene: Scene, duration: number) => void
}) {
  const [draft, setDraft] = useState(scene.duration.toFixed(1))
  // 값이 밖에서 바뀌면(장면 이동) 입력이 따라간다. **같은 수를 가리키는 동안은 입력한 글자를
  // 그대로 둔다** — `toFixed(1)`로 다시 쓰면 `3.25`를 입력하는 순간 `3.3`으로 바뀌어 사용자가
  // 소수 둘째 자리를 넣을 수 없다.
  useEffect(() => {
    setDraft((current) =>
      Number.parseFloat(current) === scene.duration ? current : scene.duration.toFixed(1))
  }, [scene.duration, scene.role, scene.question_id])

  const narration = narrationLength(scene)
  const cuts = cutsNarration(scene, scene.duration)
  return (
    <div className="field" data-field="길이">
      <div className="t-label field__label">길이</div>
      <div className="duration">
        <div className="duration__row">
          <span className={`input input--number${cuts ? ' input--warn' : ''}`}>
            <input
              type="number"
              data-testid="input-길이"
              value={draft}
              min={0.1}
              step={0.1}
              onChange={(event) => {
                setDraft(event.target.value)
                const next = Number.parseFloat(event.target.value)
                if (Number.isFinite(next) && next > 0) onDuration(scene, next)
              }}
            />
            <span className="t-caption">초</span>
          </span>
          {/* **낭독이 없는 장면은 `—`다.** `hook`·`cta`·`countdown`에는 `audio_duration`이
              없고, 없는 값을 근거로 경고를 띄우면 고칠 것이 없는 사용자가 경고를 본다
              (확정 스펙 7.1). */}
          <span className="t-caption mono">
            낭독 {narration === null ? '—' : `${narration.toFixed(1)}초`}
          </span>
        </div>
        {cuts && narration !== null && (
          <Notice kind="warn" title="낭독보다 짧다" testid="notice-duration-warn">
            낭독 {seconds(narration)}보다 짧아 문장 끝이 잘린다. 값은 적용됐다.
          </Notice>
        )}
      </div>
    </div>
  )
}

/** 눈금 100 = 게인 1.0 (D2 확정 스펙 5장). 파일에 사는 값은 눈금이 아니라 선형 게인이다. */
const UI_PER_GAIN = 100

/**
 * 슬라이더가 끌 수 있는 최대 눈금.
 *
 * **계약의 상한이 아니다.** `audio.voice_volume`·`audio.sfx_volume`에는 상한이 없고(최종
 * 오디오는 `alimiter`가 -1 dBFS에서 잡는다) 손으로 더 큰 값을 적은 `project.json`도 열린다 —
 * 그때 이 컨트롤은 값을 깎지 않고 손잡이만 끝에 두고 수치는 실제 값을 적는다. 시안이 0~100으로
 * 그렸지만 그 범위로는 **원본보다 키우는 조작이 화면에서 불가능해진다** (확정 스펙 5장이
 * "상한을 두지 않는다"고 적은 값이다).
 */
const SLIDER_MAX_UI = 200

/**
 * 트랙 볼륨 하나 (#81).
 *
 * **입력 중인 문자열을 들지 않는다** — `DurationField`와 달리 슬라이더는 중간 상태가 없다.
 * 값이 곧 눈금이고, 눈금은 정수라 `"3."` 같은 것이 나올 자리가 없다.
 */
function VolumeField ({ label, testid, gain, onChange, zeroHint }: {
  label: string
  testid: string
  gain: number
  onChange: (gain: number) => void
  /** 0의 뜻이 트랙마다 다르다 — 효과음은 아예 만들지 않고, 낭독은 트랙이 흐르되 들리지 않는다. */
  zeroHint?: string
}) {
  const ui = Math.round(gain * UI_PER_GAIN)
  return (
    <div className="field" data-field={label}>
      <div className="t-label field__label">{label}</div>
      <div className="volume">
        <div className="volume__row">
          <input
            type="range"
            className="volume__slider"
            data-testid={`slider-${testid}`}
            min={0}
            max={SLIDER_MAX_UI}
            step={1}
            // 범위 밖 값(손으로 고친 파일)에서는 손잡이가 끝에 선다. 값을 깎지 않는 것이
            // 요점이다 — 화면에 들어오는 순간 `project.json`이 조용히 달라지면 안 된다.
            value={Math.min(ui, SLIDER_MAX_UI)}
            aria-label={label}
            onChange={(event) => onChange(Number(event.target.value) / UI_PER_GAIN)}
          />
          <span className="mono volume__value" data-testid={`volume-${testid}`}>{ui}</span>
        </div>
        {/* 100이 원본 레벨이라는 것과, 넘겨도 되는 이유를 값 옆에 둔다. `text/2`다 — 읽는
            11px 문구에 `text/3`을 쓰면 소형 텍스트 AA에 미달한다 (확정 스펙 1.7). */}
        <div className="t-caption">
          {ui === 0
            ? zeroHint ?? '들리지 않는다'
            : ui > UI_PER_GAIN
              ? '100이 원본 레벨 · 넘는 만큼은 리미터가 -1 dBFS에서 잡는다'
              : '100이 원본 레벨'}
        </div>
      </div>
    </div>
  )
}

function Section ({ title, hint, testid, children }: {
  title: string
  hint: string
  testid: string
  children: ReactNode
}) {
  return (
    <section className="section" data-testid={testid}>
      <div className="section__head">
        <span className="t-label section__title">{title}</span>
        <span className="t-caption">{hint}</span>
      </div>
      <div className="section__body">{children}</div>
    </section>
  )
}

/** 기계가 만든 값은 mono, 사람이 읽는 문장은 본문 서체다 (확정 스펙 2.2). */
function Field ({ label, value, prose, hint }: {
  label: string
  value: string
  prose?: boolean
  /** 값이 왜 읽기 전용인지처럼 값만으로는 알 수 없는 것. 11px는 `text/2`다 (확정 스펙 1.7). */
  hint?: string
}) {
  return (
    <div className="field" data-field={label}>
      <div className="t-label field__label">{label}</div>
      <div className={prose ? 'field__value field__value--prose' : 'field__value mono'}>
        {value}
        {hint && <div className="t-caption field__hint">{hint}</div>}
      </div>
    </div>
  )
}
