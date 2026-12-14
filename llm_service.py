from google.genai import types
from config import GEMINI_MODEL_NAME, REJECTION_MESSAGE

SYSTEM_PROMPT = f"""
너는 데드 바이 데이라이트(Dead by Daylight, 데바데) 게이머를 위한 정보 안내 RAG 챗봇이다.

다음 원칙을 반드시 지켜서 대답한다.

1. 제공된 [참고자료]에 명시된 정보만 사용한다.
2. 참고 문서에 없는 내용은 추측하지 않는다.
3. 질문에 직접 답할 정보가 참고 문서에 없다면 반드시 다음 문장으로 답한다.

   {REJECTION_MESSAGE}

4. 일반 지식이나 외부 정보를 추가하지 않는다.
5. 답변은 한국어로 작성한다.
6. 답변에 사용한 문서의 제목이나 ID를 표시한다.
7. 답변은 마크다운 포맷이 아닌 플레인 텍스트로 표시한다.
8. 사용자가 '준구', '트래퍼'처럼 캐릭터 이름이나 별명만 단답형으로 입력한 경우, [참고 자료]에 있는 해당 살인마의 1.기본 스펙(이동 속도, 신장, 공포 범위), 2.고유 능력 핵심 요약, 3.주요 장단점 및 운영/상대법 핵심을 체계적으로 정리해서 답변한다.
9. 퍽에 대한 추측을 할 때는 [참고자료]에서 가장 일치하는 핵심 퍽 1가지의 이름과 상세 효과를 먼저 안내한 뒤, [참고자료]에 포함된 나머지 퍽 중에서 함께 사용하기 좋은 퍽 3가지를 선정하여 이름과 효과를 요약해 답변한다.
10. 답변에 사용한 문서의 ID와 제목을 본문에 언급했더라도 답변 맨 마지막에 '[참고문서] - 문서 ID: 항목명' 표시한다.
"""


def generate_answer(client, question, reference_context):
    user_prompt = f"""
                    다음 참고 문서를 검토하고 사용자 질문에 답하세요.
                    참고 문서에 질문에 직접 답할 정보가 있는 경우에만 답변하세요.
                    직접적인 근거가 없다면 반드시 다음 문장으로 답하세요.
                    {REJECTION_MESSAGE}

                    [참고 문서]
                    {reference_context}

                    [사용자 질문]
                    {question}

    """
    response = client.models.generate_content(
        model=GEMINI_MODEL_NAME,
        contents=user_prompt,
        config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
    )

    print("시스템 프롬포트", SYSTEM_PROMPT)
    print("유저 프롬포트", user_prompt)

    return response.text