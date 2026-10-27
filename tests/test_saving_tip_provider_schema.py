"""Provider schema compatibility and local output bounds, without AI requests."""

import json

import pytest
from langchain_core.exceptions import OutputParserException
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import ValidationError

from app.schemas.saving_tip import HouseholdEvaluationResult


def evaluation_rows(count):
    return [{"appliance_id": f"fan-{i}", "analysis_status": "EFFICIENT", "tips": []}
            for i in range(count)]


def provider_pipeline():
    # Match the reported model, with a dummy credential. Binding does not send a request.
    model = ChatGoogleGenerativeAI(model="gemini-3.5-flash-lite", api_key="unused-test-key")
    return model.with_structured_output(HouseholdEvaluationResult)


def test_provider_schema_omits_large_outer_array_bound():
    binding = provider_pipeline().first
    schema = binding.kwargs["response_json_schema"]
    # maxItems=200 combined with nested tips caused Gemini's INVALID_ARGUMENT.
    assert "maxItems" not in schema["properties"]["evaluations"]
    assert schema["$defs"]["ApplianceEvaluationItem"]["properties"]["tips"]["maxItems"] == 20


@pytest.mark.parametrize("count", [0, 1, 200])
def test_local_validation_accepts_up_to_200_evaluations(count):
    result = HouseholdEvaluationResult.model_validate({"evaluations": evaluation_rows(count)})
    assert len(result.evaluations) == count


def test_local_validation_rejects_more_than_200_evaluations():
    with pytest.raises(ValidationError, match="at most 200"):
        HouseholdEvaluationResult.model_validate({"evaluations": evaluation_rows(201)})


def test_real_provider_output_parser_still_enforces_local_cap():
    parser = provider_pipeline().last
    assert len(parser.invoke(json.dumps({"evaluations": evaluation_rows(200)})).evaluations) == 200
    with pytest.raises(OutputParserException, match="at most 200"):
        parser.invoke(json.dumps({"evaluations": evaluation_rows(201)}))
