import math
from embedding_service import create_embedding, prepare_question_for_embedding

# 유사도를 계산하기 위한 코사인 유사도 코드
def cosine_similarity(vector_a, vector_b):
    dot_product = 0
    magnitude_a = 0
    magnitude_b = 0

    for element_a, element_b in zip(vector_a, vector_b):
        dot_product += element_a * element_b
        magnitude_a += element_a * element_a
        magnitude_b += element_b * element_b

    magnitude_a = math.sqrt(magnitude_a)
    magnitude_b = math.sqrt(magnitude_b)

    if magnitude_a == 0 or magnitude_b == 0: return 0.0
    similarity = dot_product / (magnitude_a * magnitude_b)
    return similarity

# doc_index는 지식이 이미 임베딩 형태로 저장되었다는 것을 가정
# question을 임베딩으로 바꾸고 그것으로 코사인 유사도를 계산한 다음에
# top_k개 만큼 유사도가 높은 것을 추출한다.
def retrieve_docs_by_embedding(client, doc_index, question, top_k):
    question_text = prepare_question_for_embedding(question)
    question_embedding = create_embedding(client, question_text)
    retrieval_result = []

    for idx_item in doc_index:
        document = idx_item["document"]
        doc_embedding = idx_item["embedding"]
        similarity = cosine_similarity(question_embedding, doc_embedding)
        retrieval_result.append(
            {"similarity": similarity, "document": document}
        )
    retrieval_result.sort(key=lambda result: result["similarity"], reverse=True)
    return retrieval_result[:top_k]

def filter_results_by_similarity(retrieval_results, min_similarity):
    filtered_results = []
    for result in retrieval_results:
        if result["similarity"] >= min_similarity:
            filtered_results.append(result)
    return filtered_results