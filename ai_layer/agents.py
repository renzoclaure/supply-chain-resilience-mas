# ai_layer/agents.py

import os

import time
from typing import TypedDict, Dict, Any, List
from ai_layer.decision_schema import FinalDecision, structured_decision_model

from dotenv import load_dotenv

from langgraph.graph import StateGraph, START, END
from langchain_core.tools import tool
from langchain_core.runnables.config import RunnableConfig
from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI

from langchain_huggingface import HuggingFaceEmbeddings
from ai_layer.policy_store import (
    EMBEDDING_MODEL, RETRIEVAL_K, REBUILD_MESSAGE, collection_name, open_policy_store,
    policy_documents, verify_policy_documents,
)
from ai_layer.twin_interface import ACTION_GUIDANCE, SNAPSHOT_GUIDANCE, execute_audited_tool
#from langchain_google_genai import ChatGoogleGenerativeAI



# 0. Load environment variables from the .env file
load_dotenv()

# Resolve OpenMP conflict for HuggingFace embeddings
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"

# ==========================================
# 1. LLM CONFIGURATION
# ==========================================
INTER_CALL_PAUSE_SECONDS = 3
# Low reasoning effort limits latency and cost; responses remain stochastic.
llm_risk = ChatOpenAI(
    model="gpt-5-mini",
    reasoning_effort="low",
    max_retries=2,    # Retry eligible provider errors; exhausted failures still propagate.
)
# Role prompts, rather than temperature, distinguish discussion perspectives.
llm_default = ChatOpenAI(
    model="gpt-5-mini",
    reasoning_effort="low",
    max_retries=2,
)

# ==========================================
# 2. SHARED STATE & PYDANTIC MODELS
# ==========================================
class SupplyChainState(TypedDict):
    environment_snapshot: Dict[str, Any]
    negotiation_history: List[str]
    contingency_guidelines: str
    retrieved_documents: List[Dict[str, Any]]
    revision_count: int  # Completed logistics replies to procurement, not risk diagnoses.
    final_action: Dict[str, Any]  # Will store the structured dict output


# ==========================================
# 3. TOOLS (The Bridge to SimPy)
# ==========================================
@tool
def dispatch_emergency_truck(qty: int, expedited: bool, config: RunnableConfig):
    """
    Submit one audited emergency shipment; scheduling is not delivery.
    The physical model may reduce or reject the original requested quantity.
    A recorded decision_id in config identifies the authoritative proposal.
    """
    return execute_audited_tool("dispatch_emergency_truck", config)

@tool
def adjust_supplier_capacity(new_rate: int, config: RunnableConfig):
    """
    Apply an audited delivery-quantity change to the controllable supplier.
    new_rate means units per delivery, not production speed or daily capacity.
    """
    return execute_audited_tool("adjust_supplier_capacity", config)

@tool
def modify_safety_stock(new_s: int, config: RunnableConfig):
    """
    Apply an audited DC reorder-point change within its operating capacity.
    This does not change the raw-material stock or create new inventory.
    """
    return execute_audited_tool("modify_safety_stock", config)


@tool
def maintain_current_policy(config: RunnableConfig):
    """Record a justified decision to leave settings unchanged; no physical mutation."""
    return execute_audited_tool("maintain_current_policy", config)

# ==========================================
# 4. NODES (LLM Agents & Knowledge Layer)
# ==========================================
# Risk Agent Node
def risk_node(state: SupplyChainState):
    print("-> [Risk Agent] Evaluating disruption severity via LLM...")
    
    prompt = ChatPromptTemplate.from_messages([
        ("system", "You are the Risk Analyst. Diagnose the current operating state and observed stockout exposure. Do not propose solutions or turn an unknown arrival time into a deadline. Use at most 150 words: observed facts, conditional risks, and unknowns. " + SNAPSHOT_GUIDANCE),
        ("human", "Telemetry/Environment Snapshot: {snapshot}")
    ])
    
    chain = prompt | llm_risk
    response = chain.invoke({"snapshot": state.get("environment_snapshot", {})})
    
    # Return a new list so a later node cannot rewrite an earlier state snapshot.
    history = list(state.get("negotiation_history", []))
    history.append(f"Risk Analyst: {response.content}")
    
    time.sleep(INTER_CALL_PAUSE_SECONDS) # Fixed provider-throttling pause, not simulated time.

    return {"negotiation_history": history, "revision_count": 0}

# ==========================================
# VECTOR DATABASE SETUP (Global Load)
# ==========================================
# Read the prepared complete-policy collection; never fall back to old fragments.
# Missing or stale evidence stops startup with an explicit rebuild instruction.
embeddings_model = HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)
vector_db = open_policy_store(embeddings_model)
policy_index_name = collection_name()

def knowledge_retrieval_node(state: SupplyChainState):
    """Retrieve two complete policies by similarity, without rewriting their rules."""
    print("-> [Knowledge Layer] Querying Local Vector DB for dynamic policies...")
    
    # Retrieve policies using observed operating state, not inventory alone.
    snapshot = state.get("environment_snapshot", {})
    search_query = (
        f"Factory state {snapshot.get('factory_state')}; breakdown {snapshot.get('factory_broken')}. "
        f"Finished goods {snapshot.get('factory_finished_goods')}; "
        f"raw materials {snapshot.get('available_raw_material')}. "
        "Contingency policies for production interruption, raw-material starvation and emergency logistics."
    )
    
    # Keep top-two selection, now over complete, distinct policy paragraphs.
    expected = policy_documents()
    if collection_name(expected) != policy_index_name:
        # Do not mix a manual edited during this run with the already-open index.
        raise RuntimeError(REBUILD_MESSAGE + " Restart the simulation after rebuilding.")
    docs = vector_db.similarity_search(search_query, k=min(RETRIEVAL_K, len(expected)))
    verify_policy_documents(docs, expected, require_all=False)
    
    # Keep the exact retrieved text for later review of the stated justification.
    retrieved_rules = "\n\n".join(doc.page_content for doc in docs)
    
    print(f"   [!] Retrieved {len(docs)} relevant policies from ChromaDB.")
    
    return {"contingency_guidelines": retrieved_rules,
            "retrieved_documents": [{"content": doc.page_content, **doc.metadata,
                                     "collection_name": policy_index_name} for doc in docs]}


# Logistics Agent Node
def logistics_node(state: SupplyChainState):
    """Make the initial proposal before procurement reviews it."""
    return _logistics_turn(state, revision=False)


def logistics_revision_node(state: SupplyChainState):
    """Reply once to procurement; graph edges, not model agreement, bound the debate."""
    return _logistics_turn(state, revision=True)


def _logistics_turn(state: SupplyChainState, *, revision: bool):
    """Share physical guidance while giving proposal and reply distinct tasks."""
    stage = "reply" if revision else "proposal"
    print(f"-> [Logistics Agent] Preparing {stage} via LLM...")
    task = (
        "Respond explicitly to the Procurement Manager's review. For each objection, "
        "accept it and revise your proposal, or retain your proposal with an evidence-based reason. "
        "State any unresolved disagreement; do not claim procurement accepted your reply. "
        if revision else
        "Formulate an initial tactical recovery proposal for procurement to review. "
    )
    
    prompt = ChatPromptTemplate.from_messages([
        ("system", (
            "You are the Logistics Director. Review the telemetry and the Risk Analyst's diagnosis. "
            + task + "Use at most 180 words, identifying the proposed action, evidence, and limitations.\n\n"
            "CRITICAL PHYSICAL CONSTRAINTS:\n"
            "1. You CANNOT recommend dispatching an emergency truck ('dispatch_emergency_truck') if the "
            "factory's finished goods inventory ('factory_finished_goods') is 0. You cannot ship what does not exist.\n"
            "2. Use factory_state to distinguish DOWN from STARVED and PRODUCING. "
            "Empty raw stock can coexist with a batch currently being processed; it does not prove a breakdown. "
            "Consider dc_unreserved_space_units and truck_capacity_units before proposing a shipment. "
            "Use retrieved policies as evidence and state missing assumptions explicitly. "
            + SNAPSHOT_GUIDANCE + "\n" + ACTION_GUIDANCE
        )),
        ("human", "Environment Snapshot: {snapshot}\nRetrieved Policies: {guidelines}\nNegotiation History: {history}")
    ])
    
    chain = prompt | llm_default
    response = chain.invoke({
        "snapshot": state.get("environment_snapshot", {}),
        "guidelines": state.get("contingency_guidelines", ""),
        "history": "\n".join(state.get("negotiation_history", []))
    })
    
    history = list(state.get("negotiation_history", []))
    history.append(f"Logistics Director ({stage}): {response.content}")

    time.sleep(INTER_CALL_PAUSE_SECONDS) # Same pause for proposal and reply.
    result = {"negotiation_history": history}
    if revision:
        result["revision_count"] = state.get("revision_count", 0) + 1
    return result


# Procurement Agent Node
def procurement_node(state: SupplyChainState):
    print("-> [Procurement Agent] Reviewing supply lines via LLM...")
    
    prompt = ChatPromptTemplate.from_messages([
        ("system", "You are the Procurement Manager. Review the Logistics Director's actual proposal in the history, not an independent hypothetical plan. Prioritize cost containment while acknowledging stockout risk. Assess the retrieved Procurement Rule against the observation. Identify what you accept, specific objections, and a feasible alternative if needed. State which policy quantities cannot be evaluated from the model. Do not invent monetary savings. Use at most 180 words. " + SNAPSHOT_GUIDANCE + "\n" + ACTION_GUIDANCE),
        ("human", "Environment Snapshot: {snapshot}\nContingency Manual: {guidelines}\nNegotiation History: {history}")
    ])
    
    chain = prompt | llm_default
    response = chain.invoke({
        "snapshot": state.get("environment_snapshot", {}),
        "guidelines": state.get("contingency_guidelines", ""),
        "history": "\n".join(state.get("negotiation_history", []))
    })
    
    history = list(state.get("negotiation_history", []))
    history.append(f"Procurement Manager (review): {response.content}")
    return {"negotiation_history": history}


def orchestrator_node(state: SupplyChainState):
    """Strategic Orchestrator: Compiles the final decision forcing structured JSON output"""
    print("-> [Orchestrator] Synthesizing debate and formatting structured decision...")
    
    prompt = ChatPromptTemplate.from_messages([
        ("system", "You are the Strategic Orchestrator of the Supply Chain. Review the observation, retrieved policies, logistics proposal, procurement review, and logistics reply. Select one available tool; do not imply multiple actions will execute. Return the required schema with a non-empty academic_justification explaining the evidence, limitations, and tradeoff. Explicitly address procurement's objections and whether the logistics reply resolves them. Reject objections that confuse stock locations or contradict recorded outcomes. Base expected benefits only on the selected action, not hypothetical supplier requests. If disagreement remains, explain your arbitration; completion of this fixed exchange does not prove consensus. A proposal is not proof of execution or policy compliance. " + SNAPSHOT_GUIDANCE + "\n" + ACTION_GUIDANCE),
        ("human", "Snapshot: {snapshot}\nGuidelines: {guidelines}\nDebate History: {history}\n"
         "Return one JSON object matching the supplied schema. Do not call a function "
         "or wrap the decision in a name/arguments tool-call envelope.")
    ])
    
    # The API returns decision data; it does not execute or select an API tool.
    structured_llm = structured_decision_model(llm_default)
    chain = prompt | structured_llm
    
    # The response here is a FinalDecision Pydantic object, not an AIMessage
    decision_obj = chain.invoke({
        "snapshot": state.get("environment_snapshot", {}),
        "guidelines": state.get("contingency_guidelines", ""),
        "history": "\n".join(state.get("negotiation_history", []))
    })
    
    # Convert Pydantic object to dictionary to map to our TypedDict state
    action = {
        "tool_name": decision_obj.tool_name,
        "kwargs": decision_obj.arguments.model_dump(),
        "academic_justification": decision_obj.academic_justification
    }
    
    return {"final_action": action}


# ==========================================
# 5. ROUTING & GRAPH COMPILATION
# ==========================================
# Fixed protocol: one proposal, one review, one reply, then arbitration.
# No agent can request another round. A successful cycle makes five logical
# LLM calls (risk + three discussion turns + orchestrator), excluding retries.
# Discussion nodes only produce text; main.py executes the final audited action.
workflow = StateGraph(SupplyChainState)

workflow.add_node("risk_node", risk_node)
workflow.add_node("knowledge_retrieval_node", knowledge_retrieval_node)
workflow.add_node("logistics_node", logistics_node)
workflow.add_node("procurement_node", procurement_node)
workflow.add_node("logistics_revision_node", logistics_revision_node)
workflow.add_node("orchestrator_node", orchestrator_node)

workflow.add_edge(START, "risk_node")
workflow.add_edge("risk_node", "knowledge_retrieval_node")
workflow.add_edge("knowledge_retrieval_node", "logistics_node")
workflow.add_edge("logistics_node", "procurement_node")
workflow.add_edge("procurement_node", "logistics_revision_node")
workflow.add_edge("logistics_revision_node", "orchestrator_node")
workflow.add_edge("orchestrator_node", END)

ai_orchestrator = workflow.compile()


def cognitive_configuration():
    """Whitelist public experiment settings; never serialize entire API clients."""
    return {
        "provider": "openai",
        "risk_model": {"requested_model": llm_risk.model_name, "temperature": llm_risk.temperature,
                       "reasoning_effort": llm_risk.reasoning_effort,
                       "sdk_max_retries": llm_risk.max_retries},
        "discussion_model": {"requested_model": llm_default.model_name, "temperature": llm_default.temperature,
                             "reasoning_effort": llm_default.reasoning_effort,
                             "sdk_max_retries": llm_default.max_retries},
        "protocol": "one_proposal_one_review_one_reply_then_arbitration",
        "logical_model_calls_per_successful_cycle": 5,
        "configured_pause_seconds_per_successful_cycle": 3 * INTER_CALL_PAUSE_SECONDS,
        "structured_output": {"method": "json_schema", "strict": True},
        "policy_collection": policy_index_name, "embedding_model": EMBEDDING_MODEL,
        "retrieval_k": RETRIEVAL_K,
    }
