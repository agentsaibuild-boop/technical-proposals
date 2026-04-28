"""Streamlit chat — entry point за Technical Proposals Agent."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from src import config


st.set_page_config(
    page_title="Технически предложения — ЦАИС",
    page_icon="📝",
    layout="wide",
)

st.title("📝 Технически предложения за ЦАИС")
st.caption("Anti-халюцинационен агент с RAG върху минали оферти")


with st.sidebar:
    st.header("⚙️ Входни данни")

    st.subheader("1. Тръжна документация")
    tender_files = st.file_uploader(
        "PDF/DOCX от ЦАИС",
        type=["pdf", "docx"],
        accept_multiple_files=True,
        key="tender",
    )

    st.subheader("2. Линеен график")
    schedule_files = st.file_uploader(
        "Excel/PDF (от schedule-generator)",
        type=["xlsx", "pdf"],
        accept_multiple_files=True,
        key="schedule",
    )

    st.subheader("3. Архив минали оферти")
    st.text(f"От: {config.ARCHIVE_DIR}")
    if config.ARCHIVE_DIR.exists():
        offer_count = len(list(config.ARCHIVE_DIR.glob("*.pdf"))) + len(
            list(config.ARCHIVE_DIR.glob("*.docx"))
        )
        st.metric("Оферти в индекс", offer_count)

    st.subheader("4. Нормативи")
    st.text(f"От: {config.KNOWLEDGE_DIR}")

    st.divider()
    if st.button("🔄 Преиндексирай ChromaDB", use_container_width=True):
        st.info("TODO: document_indexer.index_documents()")


if "messages" not in st.session_state:
    st.session_state.messages = []
    st.session_state.plan = None
    st.session_state.written_sections = []

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

if prompt := st.chat_input("Питай или дай инструкция..."):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        response = "TODO: chat_handler.process(prompt)"
        st.markdown(response)
        st.session_state.messages.append({"role": "assistant", "content": response})


with st.expander("📊 Прогрес"):
    if st.session_state.plan:
        total = len(st.session_state.plan)
        done = len(st.session_state.written_sections)
        st.progress(done / total if total else 0)
        st.caption(f"{done}/{total} раздела готови")
    else:
        st.caption("Качи тръжна документация и започни планирането")
