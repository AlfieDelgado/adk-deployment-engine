"""Docker build operations module for ADK Agents deployment.

This module provides Docker-related functionality including template modification,
build directory creation, and file management.
"""

import fnmatch
import logging
import os
import shutil
import tempfile
from pathlib import Path


def engine_dir():
    """The deployment engine's own root (this file's parent's parent), whatever the working directory.

    Returns:
        Path: Directory holding the engine's main.py, shared/ and Dockerfile.template
    """
    return Path(__file__).parent.parent


def modify_dockerfile_template(agent_name, config):
    """Modify Dockerfile.template based on agent configuration.

    Args:
        agent_name: Name of the agent
        config: Agent configuration dictionary

    Returns:
        str: Modified Dockerfile content
    """
    # Determine the template path - check if we're in a submodule
    current_dir = Path(__file__).parent
    template_path = current_dir.parent / "Dockerfile.template"

    # If template not found in submodule parent, try current directory
    if not template_path.exists():
        template_path = Path("Dockerfile.template")

    if not template_path.exists():
        raise FileNotFoundError(f"Dockerfile.template not found at {template_path}")

    with open(template_path) as f:
        dockerfile_content = f.read()

    # Docker configuration
    docker_config = config.get("docker", {})
    system_packages = docker_config.get("system_packages", [])

    # Support both old (extra_steps) and new (pre_copy/post_copy) formats
    extra_steps = docker_config.get("extra_steps", [])
    pre_copy_steps = docker_config.get("extra_steps_pre_copy", [])
    post_copy_steps = docker_config.get("extra_steps_post_copy", [])
    
    # For backward compatibility: if using old extra_steps, put them in pre_copy
    if extra_steps and not pre_copy_steps:
        pre_copy_steps = extra_steps

    # Replace placeholders with actual content
    replacements = {
        "{AGENT_NAME}": agent_name
    }

    # Handle system packages
    if system_packages:
        packages_block = "RUN apt-get update && apt-get install -y --no-install-recommends \\"
        for pkg in system_packages:
            packages_block += f"\n        {pkg} \\"
        packages_block += "\n    && rm -rf /var/lib/apt/lists/*"
        replacements["# SYSTEM_PACKAGES_PLACEHOLDER"] = packages_block
    else:
        replacements["# SYSTEM_PACKAGES_PLACEHOLDER"] = ""

    # Handle pre-copy steps (before COPY . .)
    if pre_copy_steps:
        replacements["# PRE_COPY_STEPS_PLACEHOLDER"] = "\n".join(pre_copy_steps)
    else:
        replacements["# PRE_COPY_STEPS_PLACEHOLDER"] = ""

    # Handle post-copy steps (after COPY . .)
    if post_copy_steps:
        replacements["# POST_COPY_STEPS_PLACEHOLDER"] = "\n".join(post_copy_steps)
    else:
        replacements["# POST_COPY_STEPS_PLACEHOLDER"] = ""
    
    # Handle legacy extra_steps placeholder for backward compatibility
    replacements["# EXTRA_STEPS_PLACEHOLDER"] = ""

    # Apply all replacements
    for placeholder, replacement in replacements.items():
        dockerfile_content = dockerfile_content.replace(placeholder, replacement)

    return dockerfile_content


def parse_dockerignore():
    """Parse .dockerignore file and return list of ignore patterns.

    Returns:
        list: Ignore patterns from .dockerignore
    """
    # Determine the .dockerignore path - check if we're in a submodule
    current_dir = Path(__file__).parent
    dockerignore_path = current_dir.parent / ".dockerignore"

    # If .dockerignore not found in submodule parent, try current directory
    if not dockerignore_path.exists():
        dockerignore_path = Path(".dockerignore")

    ignore_patterns = []

    if dockerignore_path.exists():
        with open(dockerignore_path, 'r') as f:
            for line in f:
                line = line.strip()
                # Skip empty lines and comments
                if line and not line.startswith('#'):
                    ignore_patterns.append(line)

    return ignore_patterns


def should_ignore(path, ignore_patterns, base_path):
    """Check if a path should be ignored based on .dockerignore patterns.

    Args:
        path: Path to check
        ignore_patterns: List of ignore patterns (including negation patterns with !)
        base_path: Base path for relative calculations

    Returns:
        bool: True if path should be ignored
    """
    relative_path = path.relative_to(base_path) if path.is_absolute() else path

    # Convert path to string for pattern matching
    path_str = str(relative_path)

    # Track final result - last matching pattern wins
    is_ignored = False

    for pattern in ignore_patterns:
        is_negation = pattern.startswith('!')
        effective_pattern = pattern[1:] if is_negation else pattern

        # Handle patterns with ** (recursive)
        if '**' in effective_pattern:
            # Convert **/pattern to */pattern for fnmatch
            test_pattern = effective_pattern.replace('**/', '*')
            # Convert pattern/** to pattern/*
            if test_pattern.endswith('/**'):
                test_pattern = test_pattern[:-3] + '/*'
        else:
            test_pattern = effective_pattern

        # Check if path matches pattern exactly
        if fnmatch.fnmatch(path_str, test_pattern):
            is_ignored = not is_negation
            continue

        # Check if directory name matches pattern (for patterns like __pycache__)
        if path.is_dir() and fnmatch.fnmatch(path.name, test_pattern):
            is_ignored = not is_negation
            continue

        # Also check if any parent directory matches
        path_parts = Path(path_str).parts
        for i in range(len(path_parts)):
            parent_path = '/'.join(path_parts[:i+1])
            if fnmatch.fnmatch(parent_path, test_pattern):
                is_ignored = not is_negation
                continue

        # Special handling for patterns ending with / (directories)
        if test_pattern.endswith('/') and path.is_dir():
            dir_pattern = test_pattern[:-1]  # Remove trailing /
            # Check if directory name matches
            if fnmatch.fnmatch(path.name, dir_pattern):
                is_ignored = not is_negation
                continue
            # Check if relative path matches
            if fnmatch.fnmatch(path_str, dir_pattern):
                is_ignored = not is_negation
                continue

    return is_ignored


def copy_directory_with_ignore(src, dst, ignore_patterns, is_agent_dir=False):
    """Copy directory while respecting .dockerignore patterns.

    Args:
        src: Source directory
        dst: Destination directory
        ignore_patterns: List of ignore patterns
        is_agent_dir: Whether this is an agent directory (special handling)
    """
    for item in src.iterdir():
        # Check if the item itself should be ignored
        if should_ignore(item, ignore_patterns, src):
            logging.debug(f"Ignoring: {item.name}")
            continue

        # Skip requirements.txt in agent directories (copied separately to root)
        if is_agent_dir and item.name == "requirements.txt":
            logging.debug(f"Skipping agent requirements.txt: {item.name} (already copied to root)")
            continue

        # Skip .env.* files in agent directories (.env.secrets, .env.example, etc.)
        if is_agent_dir and item.name.startswith(".env"):
            logging.debug(f"Skipping {item.name}: (environment file - not for deployment)")
            continue

        if item.is_dir():
            dst_dir = dst / item.name
            dst_dir.mkdir(exist_ok=True)
            copy_directory_with_ignore(item, dst_dir, ignore_patterns, is_agent_dir)
        else:
            shutil.copy2(item, dst)
            logging.debug(f"Copied: {item.name}")


def create_build_directory(agent_name, config):
    """Create and setup the build directory with all necessary files.

    Args:
        agent_name: Name of the agent
        config: Agent configuration

    Returns:
        Path: Build directory path or None if failed
    """
    # Create temporary build directory
    build_dir = Path(tempfile.mkdtemp(prefix=f"adk-build-{agent_name}-"))
    logging.debug(f"Created temporary build directory: {build_dir}")

    # Determine project root for file operations
    project_root = engine_dir()

    # Check if we're running as submodule using DEPLOYMENT_ENGINE_DIR environment variable
    deployment_engine_dir = os.environ.get('DEPLOYMENT_ENGINE_DIR')
    if deployment_engine_dir and deployment_engine_dir != '.':
        # We're running from parent project, go up to main project root
        project_root = project_root.parent

    # Parse .dockerignore patterns
    ignore_patterns = parse_dockerignore()
    logging.debug(f"Loaded {len(ignore_patterns)} ignore patterns from .dockerignore")

    try:
        # Get agents directory from environment variable or default
        agents_dir = os.environ.get('AGENTS_DIR', 'agents')

        # Copy agent requirements.txt as requirements.txt in build directory
        agent_requirements = project_root / f"{agents_dir}/{agent_name}/requirements.txt"
        if agent_requirements.exists():
            shutil.copy(agent_requirements, build_dir / "requirements.txt")
            logging.debug("Copied agent requirements.txt to build directory")
        else:
            # Create empty requirements.txt if agent doesn't have one
            (build_dir / "requirements.txt").touch()
            logging.debug("Created empty requirements.txt in build directory")

        # Copy entire agent directory to build directory root, respecting .dockerignore
        agent_source = project_root / f"{agents_dir}/{agent_name}"
        if not agent_source.exists():
            raise FileNotFoundError(f"Agent directory not found: {agent_source}")

        # Check if agent has custom app structure (main.py exists in agent root)
        main_py_path = agent_source / "main.py"

        if main_py_path.exists():
            # CUSTOM APP: Keep app/ inside agent directory, only promote main.py
            logging.info(f"📦 Detected custom app for {agent_name}")

            # Add ignore patterns for custom app structure
            ignore_patterns.extend(["__pycache__", "admin", "supabase_schema.sql"])
            logging.debug(f"Added ignore patterns: __pycache__, admin, supabase_schema.sql")

            # Promote main.py from agent root to build root
            shutil.copy(main_py_path, build_dir / "main.py")
            logging.info(f"✅ Promoted {agent_name}/main.py to build root")
        else:
            # SIMPLE AGENT: Use template main.py
            logging.info(f"🎯 Detected simple agent for {agent_name}")
            main_py_path = engine_dir() / "main.py"
            if not main_py_path.exists():
                raise FileNotFoundError("main.py not found in adk-deployment-engine")
            shutil.copy(main_py_path, build_dir / "main.py")
            logging.info(f"✅ Copied template main.py for simple agent")

        # Copy entire agent directory
        agent_dest = build_dir / agent_name
        agent_dest.mkdir(exist_ok=True)
        copy_directory_with_ignore(agent_source, agent_dest, ignore_patterns, is_agent_dir=True)
        logging.info(f"✅ Copied {agent_name} to build directory")

        logging.debug(f"Build directory created successfully: {build_dir}")
        return build_dir

    except Exception as e:
        # Cleanup build directory on error
        shutil.rmtree(build_dir, ignore_errors=True)
        logging.error(f"Error setting up build directory: {e}")
        return None


def generate_deployment_artifacts(agent_name, config, build_dir):
    """Generate Dockerfile and other deployment artifacts.

    Args:
        agent_name: Name of the agent
        config: Agent configuration
        build_dir: Build directory path

    Returns:
        str: Dockerfile content
    """
    # Modify Dockerfile template
    logging.info("🔨 Modifying Dockerfile template...")
    dockerfile_content = modify_dockerfile_template(agent_name, config)

    # Write Dockerfile to build directory
    dockerfile_path = build_dir / "Dockerfile"
    with open(dockerfile_path, "w") as f:
        f.write(dockerfile_content)

    return dockerfile_content


def cleanup_deployment_resources(build_dir, original_cwd):
    """Clean up temporary resources after deployment.

    Args:
        build_dir: Build directory to cleanup
        original_cwd: Original working directory to restore
    """
    import os

    # Change back to original directory
    os.chdir(original_cwd)
    logging.debug(f"Changed back to original directory: {original_cwd}")

    # Cleanup: remove temporary build directory
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)
        logging.debug(f"Cleaned up temporary build directory: {build_dir}")

    # Cleanup: remove generated Dockerfile from root
    root_dockerfile = Path("Dockerfile")
    if root_dockerfile.exists():
        root_dockerfile.unlink()
