"""퀴즈 타입 선언 — 레지스트리(`shorts_types`)가 이 모듈의 `SHORTS_TYPE`을 읽는다.

장면 템플릿은 아직 스텁이다 (#12). 이 파일이 하는 일은 그 이슈가 채울 자리와 퀴즈의
산출물 조건, 설정 요구를 **한 곳에** 고정하는 것이다.
"""

from __future__ import annotations

from ...schemas.quiz import QUIZ_SCHEMA, TYPE
from ...shorts_types import ShortsType
from . import quiz_file
from .quiz_generator import check_config, generate
from .quiz_review import review
from .scene_template import build

SHORTS_TYPE = ShortsType(
    name=TYPE,
    # 파일명도 검증도 스키마 하나에서 나온다. 앱이 이 파일을 읽고 쓰는 경로(#28)가
    # 레지스트리를 지나는 것도 이 값 때문이다 — `api.py`는 `quiz.json`을 적을 수 없다.
    content_schema=QUIZ_SCHEMA,
    generator=generate,
    scene_template=build,
    # 문제 수 허용 범위(3~5)는 퀴즈의 규칙이다. 파이프라인이 run 디렉터리를 만들기 전에
    # 부른다 — 설정 오류 하나로 빈 run 디렉터리가 남지 않는다.
    config_check=check_config,
    # 임계값 판정은 퀴즈의 규칙이다 (퀴즈 스펙 5장). 파이프라인은 결과 항목만 경고로
    # 옮기고, `confidence`가 무엇인지도 임계값을 어디서 읽는지도 모른다 (#11).
    content_review=review,
    # 완성된 문제 YAML 파일 (#144). 파이프라인이 run 디렉터리를 만들기 전에 부르고, 이 경로는
    # 생성기·검증기·메타데이터 생성기를 부르지 않는다.
    content_loader=quiz_file.load,
    # 한 파일 → 롱폼 1편 + 3~5문제 쇼츠 여러 편 (#154). 묶음 경계는 문제 수가 정한다.
    content_splitter=quiz_file.split,
    # 새 앱 편집 화면의 칸 판정과 상한·범위 (#203). 파일 검사와 같은 함수를 지난다.
    field_check=quiz_file.check_field,
    form_limits=quiz_file.form_limits,
    # 새 앱이 문제 파일을 열고·저장하고·검사하는 입구 (#204). 글자를 `BaseLoader`가 읽은 그대로 왕복한다.
    file_reader=quiz_file.read_file,
    file_writer=quiz_file.write_file,
    file_check=quiz_file.check_file,
    # 편집 중인 트리 → 만들 편 (#205, 정지 프레임). `load`·`split`과 같은 판정이다.
    file_parts=quiz_file.parts,
    # 낭독 대상이 `quiz.json`의 질문·정답 필드이므로 별도 대본이 없다 (PRD 6.2, 퀴즈 스펙 4장).
    produces_script=False,
    # 주제에서 바로 문제를 만든다. 요약할 원문이 없다.
    produces_summary=False,
)
