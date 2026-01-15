from typing import TypedDict, Annotated, Optional
from uuid import uuid4
import json

from fastapi import FastAPI, Query
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware

from dotenv import load_dotenv
from langgraph.graph import StateGraph, END, add_messages
from langgraph.checkpoint.memory import MemorySaver

from langchain_groq import ChatGroq
from langchain_core.messages import (
    HumanMessage,
    AIMessage,
    AIMessageChunk,
    ToolMessage,
    SystemMessage
)
from langchain_community.tools.tavily_search import TavilySearchResults

load_dotenv()

# ---------------- STATE ----------------

class State(TypedDict):
    messages: Annotated[list, add_messages]

memory = MemorySaver()

# ---------------- TOOLS ----------------

search_tool = TavilySearchResults(max_results=4)
tools = [search_tool]

# ---------------- MODEL ----------------

llm = ChatGroq(model="llama-3.1-8b-instant", temperature=0)
llm_with_tools = llm.bind_tools(tools=tools, tool_choice="auto")

async def model(state: State):
    try:
        result = await llm_with_tools.ainvoke(state["messages"])
        return {"messages": [result]}
    except Exception as e:
        return {"messages": [AIMessage(content=f"⚠️ Tool error occurred. Answering without tools.\n\n{e}")]}

async def tools_router(state: State):
    last = state["messages"][-1]

    if isinstance(last, AIMessage):
        if last.tool_calls:
            return "tool_node"
        if last.additional_kwargs.get("tool_calls"):
            return "tool_node"
    return END

async def tool_node(state: State):
    last = state["messages"][-1]
    tool_calls = last.tool_calls or last.additional_kwargs.get("tool_calls", [])
    tool_messages = []

    for tool_call in tool_calls:
        try:
            if tool_call["name"] == search_tool.name:
                result = await search_tool.ainvoke(tool_call["args"])

                tool_messages.append(
                    ToolMessage(
                        content=str(result),
                        tool_call_id=tool_call["id"],
                        name=tool_call["name"]
                    )
                )
        except Exception as e:
            tool_messages.append(
                ToolMessage(
                    content=f"Tool error: {e}",
                    tool_call_id=tool_call["id"],
                    name=tool_call["name"]
                )
            )

    return {"messages": tool_messages}

# ---------------- GRAPH ----------------

workflow = StateGraph(State)
workflow.add_node("model", model)
workflow.add_node("tool_node", tool_node)
workflow.set_entry_point("model")
workflow.add_conditional_edges("model", tools_router)
workflow.add_edge("tool_node", "model")

graph = workflow.compile(checkpointer=memory)

# ---------------- FASTAPI ----------------

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

def serialize_chunk(chunk):
    if isinstance(chunk, AIMessageChunk):
        return chunk.content
    raise TypeError("Invalid chunk")

# ---------------- SSE STREAM ----------------
system_prompt = SystemMessage(
    content=(
        "You are a careful assistant.\n\n"
        "IMPORTANT RULES:\n"
        "1. Only use tools if the question requires real-time or external information.\n"
        "2. If you use a tool, you MUST call it with a valid JSON object.\n"
        "3. If you do not need a tool, answer directly and do NOT call any tool.\n"
        "4. Never guess tool arguments.\n"
        "5. If the question is definitional or conceptual, NEVER use tools.\n"
    )
)

async def stream_chat(message: str, checkpoint_id: Optional[str]):
    new_thread = checkpoint_id is None
    thread_id = checkpoint_id or str(uuid4())

    config = {"configurable": {"thread_id": thread_id}}

    events = graph.astream_events(
        {"messages": [system_prompt, HumanMessage(content=message)]},
        version="v2",
        config=config,
    )

    if new_thread:
        yield f'data: {json.dumps({"type": "checkpoint", "checkpoint_id": thread_id})}\n\n'

    sent_any_content = False

    async for event in events:
        etype = event["event"]

        # STREAM TOKENS
        if etype == "on_chat_model_stream":
            chunk = serialize_chunk(event["data"]["chunk"])
            if chunk:
                sent_any_content = True
                yield f'data: {json.dumps({"type": "content", "content": chunk})}\n\n'

        # MODEL END (🔥 FIX FOR SHORT ANSWERS)
        elif etype == "on_chat_model_end":
            output = event["data"]["output"]

            # emit final content if no streaming happened
            if not sent_any_content and hasattr(output, "content") and output.content:
                yield f'data: {json.dumps({"type": "content", "content": output.content})}\n\n'

            # tool notification
            if output.tool_calls:
                q = output.tool_calls[0]["args"].get("query", "")
                yield f'data: {json.dumps({"type": "search_start", "query": q})}\n\n'

        # TOOL RESULTS
        elif etype == "on_tool_end":
            if isinstance(event["data"]["output"], list):
                urls = [
                    item["url"]
                    for item in event["data"]["output"]
                    if isinstance(item, dict) and "url" in item
                ]
                yield f'data: {json.dumps({"type": "search_results", "urls": urls})}\n\n'

    # END STREAM
    yield f'data: {json.dumps({"type": "end"})}\n\n'


@app.get("/chat_stream/{message}")
async def chat_stream(message: str, checkpoint_id: Optional[str] = Query(None)):
    return StreamingResponse(stream_chat(message, checkpoint_id), media_type="text/event-stream")
