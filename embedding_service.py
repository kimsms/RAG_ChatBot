import json
import time
from google import genai
from google.genai import types
from google.genai.errors import ClientError

from config import EMBEDDING_DIMENSION, EMBEDDING_MODEL_NAME, EMD_PATH


def prepare_question_for_embedding(question):
    return f"task: question answering | query: {question}"


def prepare_document_for_embedding(document):
    title = document.get("title", "none")
    category = document.get("category", "general")
    meta = document.get("meta", {})
    meta_str = " | ".join([f"{k}: {v}" for k, v in meta.items()]) if meta else ""

    # 무료 티어 토큰 한도(30,000 TPM)를 빠르게 소진하지 않도록 본문 앞부분 2,500자까지만 임베딩에 사용
    # (실제 LLM 답변 생성 시에는 document['content'] 전체가 그대로 전달되므로 답변 품질에는 영향 없음)
    content = document["content"][:2500]

    return f"category: {category} | title: {title} | meta: {meta_str} | text: {content}"


def create_embedding(client, text):
    # 429 토큰 한도 초과 발생 시 대기 후 자동 재시도
    while True:
        try:
            result = client.models.embed_content(
                model=EMBEDDING_MODEL_NAME,
                contents=text,
                config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSION)
            )
            return result.embeddings[0].values
        except ClientError as e:
            if e.code == 429:
                print(" -> 분당 토큰 한도(429) 도달! 65초 대기 후 자동으로 이어서 진행합니다...")
                time.sleep(65)
            else:
                raise e


def save_document_index(doc_index):
    index_data = {
        "embedding_model": EMBEDDING_MODEL_NAME,
        "embedding_dimension": EMBEDDING_DIMENSION,
        "item": doc_index
    }
    with open(EMD_PATH, "w", encoding="utf-8") as f:
        json.dump(index_data, f, ensure_ascii=False)


def load_saved_index():
    with open(EMD_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def load_or_create_doc_index(client, docs):
    doc_index = []
    processed_ids = set()

    # 기존에 저장된 파일이 있다면 불러와서 이어하기 준비
    if EMD_PATH.exists():
        index_data = load_saved_index()
        if (
                index_data.get("embedding_model") == EMBEDDING_MODEL_NAME
                and index_data.get("embedding_dimension") == EMBEDDING_DIMENSION
        ):
            doc_index = index_data.get("item", [])
            processed_ids = {item["document"]["id"] for item in doc_index}
            if len(processed_ids) == len(docs):
                print("저장된 전체 데바데 임베딩 인덱스를 불러왔습니다.")
                return doc_index
            print(f"중간 저장된 인덱스 발견 ({len(processed_ids)}/{len(docs)}). 이어서 생성합니다...")

    print("\n=== 데바데 지식 문서 임베딩 생성 시작 ===")
    for index, doc in enumerate(docs, start=1):
        doc_id = doc["id"]
        if doc_id in processed_ids:
            continue

        title = doc.get("title", "(제목 없음)")
        doc_text = prepare_document_for_embedding(doc)
        print(f"[{index}/{len(docs)}] 임베딩 생성 중: {doc_id} / {title}")

        doc_embedding = create_embedding(client, doc_text)
        doc_index.append({"document": doc, "embedding": doc_embedding})
        processed_ids.add(doc_id)

        # 20개마다 중간 저장 (중간에 꺼져도 처음부터 다시 안 하도록 보호)
        if index % 20 == 0:
            save_document_index(doc_index)

        # 분당 요청/토큰 속도 조절용 짧은 딜레이
        time.sleep(1.5)

    save_document_index(doc_index)
    print("임베딩 인덱스를 최종 저장했습니다:", EMD_PATH)
    print("=== 문서 임베딩 생성 완료 ===\n")
    return doc_index