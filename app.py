import os
import json
from contextlib import asynccontextmanager

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from google import genai

from config import (
    ENV_PATH, DOC_PATH, MIN_SIMILARITY, REJECTION_MESSAGE,
    STATIC_DIR, TOP_K
)
from embedding_service import load_or_create_doc_index
from llm_service import generate_answer
from retrieval_service import filter_results_by_similarity, retrieve_docs_by_embedding

class QuestionRequest(BaseModel):
    question: str = Field(min_length=1)

def create_gemini_client():
    load_dotenv(ENV_PATH)
    api_key = os.getenv("GEMINI_API_KEY")
    if api_key is None: raise RuntimeError(".env 파일에서 GEMINI_API_KEY가 없습니다.")
    client = genai.Client(api_key=api_key)
    return client

def build_reference_context1(retrieval_results):
    reference_parts = []
    for rank, result in enumerate(retrieval_results, start=1):
        doc = result["document"]
        doc_id = doc["id"]
        title = (doc.get("title") or "(제목 없음)")
        source = (doc.get("source") or "(출처 없음)")
        content = doc["content"]
        # 챗봇 서비스에 맞게 재가공 할 수 있다
        reference_part = (
            f"[참고 문서 {rank}]\n"
            f"문서 ID: {doc_id}\n"
            f"제목: {title}\n"
            f"출처: {source}\n"
            f"내용: {content}"
        )
        reference_parts.append(reference_part)
    reference_context = "\n\n".join(reference_parts)
    return reference_context

def build_reference_context(retrieval_results):
    reference_parts = []
    # 순번(enumerate) 없이 검색 결과 리스트를 순회하며 문서 정보 추출
    for result in retrieval_results:
        doc = result["document"]
        # 키 누락 예외(KeyError) 방지를 위해 get()으로 안전하게 필드 추출 및 공백 제거
        doc_id = str(doc.get("id", ""))
        title = doc.get("title") or "(제목 없음)"
        content = doc.get("content", "").strip()

        # retrieval_service에서 계산된 코사인 유사도 점수를 추출해 헤더 표시용 문자열 생성
        score = result.get("similarity") or result.get("score")
        score_str = f" (관련도: {score:.2f})" if isinstance(score, (int, float)) else ""

        # 문서 ID 접두사 규칙을 확인해 살인마 퍽과 살인마 상세 정보 카테고리를 자동 지정
        if doc_id.startswith("killer_perk_"):
            category = "살인마 기술(퍽)"
        elif doc_id.startswith("killer_"):
            category = "살인마 상세 정보"
        else:
            category = "일반 가이드"

        # 중복되는 source(나무위키 URL)는 빼고, LLM이 ID와 항목명을 바로 인용할 수 있도록 포맷 구성
        reference_part = (
            f"=== [문서 ID: {doc_id}{score_str}] ===\n"
            f"분류: {category}\n"
            f"항목명: {title}\n"
            f"상세 내용:\n{content}"
        )
        reference_parts.append(reference_part)

    # 개별 문서 블록들을 빈 줄 두 개로 연결해 프롬프트용 최종 참고 문맥 반환
    return "\n\n".join(reference_parts)

@asynccontextmanager
async def lifespan(app: FastAPI):
    print("=== RAG 웹 챗봇 초기화 ===")
    gemini_client = create_gemini_client()
    with open(DOC_PATH, "r", encoding="utf-8") as f:
        documents = json.load(f)
    print("불러온 지식 문서 수: ", len(documents))
    doc_index = load_or_create_doc_index(gemini_client, documents)

    # 여러 API 함수에서 사용할 데이터를 FastAPI app에 저장한다.
    app.state.gemini_client = gemini_client
    app.state.doc_index = doc_index
    print("사용할 문서 인덱스 수: ", len(doc_index))

    print("=== RAG 웹 챗봇 초기화 완료 ===")
    yield
    print("=== RAG 웹 챗봇 서버 종료 ===")

app = FastAPI(title="RAG Web Chatbot", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")

@app.post("/ask")
def ask(request: QuestionRequest):
    print("\n[서버] POST /ask 요청을 받았습니다.")
    question = request.question.strip()
    if question == "": raise HTTPException(status_code=400, detail="질문을 입력하세요")
    gemini_client = app.state.gemini_client
    doc_index = app.state.doc_index
    print("\n==========================")
    print("사용자 질문 : ", question)

    # 1. 임베딩 기반 문서 검색
    retrieval_results = retrieve_docs_by_embedding(gemini_client, doc_index, question, top_k=TOP_K)

    # 2. 최소 유사도 적용
    filtered_results = filter_results_by_similarity(retrieval_results, MIN_SIMILARITY)

    # MIN_SIMILARITY 이상의 문서가 없는 경우에는 REJECTION MESSAGE를 바로 출력해준다.
    if len(filtered_results) == 0:
        print("관련 근거를 찾지 못해 생성 모델을 호출하지 않습니다.")
        return {"answer": REJECTION_MESSAGE}

    # 3. 참고 문맥 구성
    reference_context = build_reference_context(filtered_results)
    print("\n=== 생성 모델에 전달할 참고 문서 === ")
    print(reference_context)

    # 4. gemini를 활용한 답변 생성
    try:
        answer = generate_answer(gemini_client, question, reference_context)
    except RuntimeError as error:
        print("\n답변 생성 오류: ", error)
        raise HTTPException(status_code=503, detail=str(error)) from error

    print("\n=== 생성된 답변 ===")
    print(answer)

    return {"answer": answer}

def main():
    uvicorn.run(app, host="127.0.0.1", port=8010)

if __name__ == "__main__":
    main()