"""Standalone assignment entry point. No AWS credentials or kubeconfig required."""
import streamlit as st

from app.team_ui import render

st.set_page_config(page_title="KubeOps Copilot · 장애 검토", page_icon="☸️", layout="wide")
st.caption("KUBEOPS COPILOT   /   INCIDENT REVIEW")
render()
