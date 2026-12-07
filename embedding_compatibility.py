"""Fit Nomic's embeddings to the pinned NVIDIA pgvector index."""

from litellm.integrations.custom_logger import CustomLogger
from litellm.types.utils import EmbeddingResponse


VECTOR_SIZE = 2048


class AutoOntologyEmbeddings(CustomLogger):
    async def async_post_call_success_hook(self, data, user_api_key_dict, response):
        if not isinstance(response, EmbeddingResponse):
            return None

        for item in response.data:
            vector = item["embedding"]
            if not isinstance(vector, list) or not vector or len(vector) > VECTOR_SIZE:
                raise ValueError("Expected a nonempty float embedding of at most 2,048 dimensions")
            # With equal zero-padding, cosine similarity is unchanged.
            item["embedding"] = vector + [0.0] * (VECTOR_SIZE - len(vector))
        return response


pad_embeddings = AutoOntologyEmbeddings()
