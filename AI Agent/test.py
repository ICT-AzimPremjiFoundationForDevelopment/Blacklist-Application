from pathlib import Path
import re

from langchain_ollama import ChatOllama
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage

# Initialize LLM
llm = ChatOllama(model="llama3.2")

SKILLS_DIR = Path(__file__).resolve().parent / "skills"
AGENT_SKILLS = {
    "poem": "rhyme",
    "story": "story-theme",
}

# Stores conversation history
messages = []

# Stores which agent has been selected
active_agent = None


def routing_agent(user_input):
    """Route only when the input contains exactly one supported keyword."""
    keywords = set(re.findall(r"\b(poem|story)\b", user_input.lower()))
    if len(keywords) == 1:
        return keywords.pop()
    return None


def build_system_prompt(agent_type):
    """
    Creates a system instruction for the selected agent.
    """

    if agent_type == "poem":
        return """
        You are a talented poet.

        Maintain poetic style throughout the conversation.

        If the user asks to enhance, modify, shorten, continue,
        or rewrite, apply those changes to the existing poem.

        Always respond as a poet.
        """

    return """
    You are a creative storyteller.

    Maintain narrative storytelling style throughout
    the conversation.

    If the user asks to continue, modify, shorten,
    rewrite, or expand, apply those changes to the
    existing story.

    Always respond as a storyteller.
    """


def load_agent_skill(agent_type):
    """Load the skill explicitly assigned to an agent."""
    skill_name = AGENT_SKILLS.get(agent_type)
    if skill_name is None:
        raise ValueError(f"No skill configured for agent: {agent_type}")

    skill_path = SKILLS_DIR / skill_name / "SKILL.md"
    return skill_path.read_text(encoding="utf-8")


print("\nWelcome!")
print("Tell me what's on your mind.")
print("Type 'bye' anytime to exit.\n")

while True:

    if active_agent is None:
        user_input = input("Tell me what's on your mind: ")
    else:
        user_input = input("You: ")

    if user_input.lower().strip() == "bye":
        print("\nSession ended.")
        break

    if active_agent is None:
        active_agent = routing_agent(user_input)
        if active_agent is None:
            print("Please include either the word 'poem' or 'story' in your input, but not both.")
            continue

        messages.append(
            SystemMessage(content=build_system_prompt(active_agent))
        )
        messages.append(
            SystemMessage(content=load_agent_skill(active_agent))
        )

    messages.append(HumanMessage(content=user_input))

    response = llm.invoke(messages)

    messages.append(
        AIMessage(content=response.content)
    )

    print("\nAI:")
    print(response.content)