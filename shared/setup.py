from setuptools import setup, find_packages

setup(
    name="adk-shared",
    version="0.5.0",
    packages=find_packages(exclude=["tests", "tests.*"]),
    # The app runtime (adk_shared.app) relies on ADK internals and on the protobuf API of a2a-sdk 1.x.
    # google-adk stays below 2.12: from there its `gcp` extra installs google-cloud-agentplatform
    # instead of google-cloud-aiplatform, so `vertexai` is no longer installed and the runtime has
    # not been tested against it.
    install_requires=[
        "python-dotenv>=1.1.1",
        "setuptools>=80.9.0",
        "google-adk[gcp,a2a]>=2.8.0,<2.12",
        "a2a-sdk>=1,<2",
    ],
    python_requires=">=3.13",
    description="Shared utilities for ADK agents deployment",
    author="Alfredo Delgado",
    url="https://github.com/AlfieDelgado/adk-deployment-engine",
)
