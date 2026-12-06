
from sentence_transformers import SentenceTransformer
from sklearn.metrics.pairwise import cosine_similarity

model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")

documents = [
    {
        "content": "Employees receive 20 days of annual leave.",
        "tenant_id": "tenant_a",
        "allowed_roles": ["HR", "Admin"]
    },
    {
        "content": "The company provides medical insurance.",
        "tenant_id": "tenant_a",
        "allowed_roles": ["Finance", "Admin"]
    },
    {
        "content": "The engineering team uses Python and Java.",
        "tenant_id": "tenant_b",
        "allowed_roles": ["Engineering", "Admin"]
    }
]

user = {
    "user_id": "ayaan",
    "tenant_id": "tenant_b",
    "role": "Engineering"
}

query = "What is my yearly vacation allowance?"


def get_authorized_documents(documents, user):
    authorized_documents = []

    for doc in documents:
        if (doc["tenant_id"] == user["tenant_id"]
                and user["role"] in doc["allowed_roles"]):
            authorized_documents.append(doc)

    return authorized_documents


authorized_documents = get_authorized_documents(documents, user)

print("Authorized documents:", len(authorized_documents))

for doc in authorized_documents:
    print(doc["content"])

if not authorized_documents:
    print("No authorized documents found.")
    exit()

document_embeddings = model.encode(
    [doc["content"] for doc in authorized_documents]
)

query_embedding = model.encode([query])

similarities = cosine_similarity(
    query_embedding, document_embeddings
)[0]

top_k = 3

ranked_indices = similarities.argsort()[::-1][:top_k]

print("\nTop-K Retrieved Documents:\n")

for index in ranked_indices:
    print(f"Score: {similarities[index]:.4f}")
    print(f"Document: {authorized_documents[index]['content']}")
    print()
