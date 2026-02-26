import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from enum import Enum

BALLERINA_ORG_URL = "https://github.com/ballerina-platform"
BALLERINA_ORG = "ballerina-platform"


@dataclass
class ConnectorKeywords:
    """Data structure for connector keywords."""
    name: str
    area: str
    vendor: str
    type: str

    def get_formatted_vendor(self) -> str:
        """Returns vendor keyword in format 'Vendor/Value'."""
        return f"Vendor/{self.vendor}" if self.vendor else ""

    def get_formatted_area(self) -> str:
        """Returns area keyword in format 'Area/Value'."""
        return f"Area/{self.area}" if self.area else ""

    def get_formatted_type(self) -> str:
        """Returns type keyword in format 'Type/Value'."""
        return f"Type/{self.type}" if self.type else ""


class ChangeType(Enum):
    """Enumeration of supported change types."""
    ADD = "add"
    REMOVE = "remove"
    MODIFY = "modify"
    REGEX_REPLACE = "regex_replace"
    RENAME = "rename"
    KEYWORD_UPDATE = "keyword_update"

    @classmethod
    def values(cls):
        """Return list of enum values."""
        return [change_type.value for change_type in cls]

    @classmethod
    def contains(cls, value):
        """Check if a value is a valid change type."""
        return value in cls.values()


def log(message, status="INFO"):
    """Formats and prints log messages."""
    status_colors = {
        "INFO": "\033[94m",    # Blue
        "SUCCESS": "\033[92m",  # Green
        "WARNING": "\033[93m",  # Yellow
        "ERROR": "\033[91m"      # Red
    }
    reset_color = "\033[0m"
    print(f"{status_colors.get(status, '')}[{status}] {message}{reset_color}")


def run_command(command, cwd=None, env=None, capture_output=False, use_shell=False, check=False):
    """
    Unified function to run subprocess commands.

    Args:
        command: Command to run (list or string)
        cwd: Working directory
        env: Environment variables
        capture_output: Whether to capture stdout/stderr
        use_shell: Whether to use shell=True
        check: Whether to raise exception on non-zero exit code

    Returns:
        subprocess.CompletedProcess object
    """
    kwargs = {
        "cwd": cwd,
        "env": env,
        "shell": use_shell
    }

    if capture_output:
        kwargs["capture_output"] = True
        kwargs["text"] = True

    if check:
        kwargs["check"] = True

    # If using shell and command is a list, join it with proper quoting
    if use_shell and isinstance(command, list):
        try:
            command = shlex.join(command)
        except AttributeError:
            # Fallback for Python < 3.8
            command = " ".join(shlex.quote(arg) for arg in command)

    return subprocess.run(command, **kwargs)


def get_repo_names(repo_list):
    """Reads the JSON file and returns a list of repository names."""
    data = read_json(repo_list)
    return [repo["name"] for repo in data.get("repositories", [])]


def get_changes(changes_file):
    """Reads the changes JSON file and returns the changes."""
    data = read_json(changes_file)
    return data.get("changes", [])


def read_json(file_path):
    """Reads a JSON file and returns the content"""
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        log(f"Error reading JSON file: {e}", "ERROR")
        return {}


def process_repos(repo_names, changes, args, pr_links, failed_repos):
    """Process the repository with the given name."""
    if not os.path.exists(args.clone_root):
        os.makedirs(args.clone_root)

    total_repos = len(repo_names)
    for index, repo_name in enumerate(repo_names, 1):
        if repo_name.strip() == "":
            log("Skipping empty repository name.", "WARNING")
            failed_repos.append(repo_name)
            continue
        print("\n" + "="*80)
        log(f"Processing repository {index}/{total_repos}: {repo_name}", "INFO")
        print("="*80)

        repo_path = os.path.join(args.clone_root, repo_name)
        branch_name = args.branch_name or "main"
        clone_and_checkout(repo_name, repo_path,
                           args.hard_reset, branch_name)

        changes_done = apply_changes(repo_name, repo_path, changes, args)

        if args.dry_run:
            log(f"Dry run completed for module {repo_name}", "INFO")
            continue

        build_success = True
        if args.build:
            # Also clean the build directory
            build_dir = os.path.join(repo_path, "build")
            if os.path.exists(build_dir):
                log(f"Removing build directory to force clean state", "INFO")
                shutil.rmtree(build_dir, ignore_errors=True)

            # Fix #13: use shlex.split to handle quoted arguments correctly
            build_command = shlex.split(args.build_command)

            # Ensure packageUser and packagePat are passed to subprocess
            build_env = os.environ.copy()
            if "packageUser" not in build_env or "packagePAT" not in build_env:
                log("Warning: packageUser or packagePAT environment variables not found", "WARNING")

            set_ballerina_version(repo_path)

            if not os.path.exists(os.path.join(repo_path, "gradlew")):
                log(f"Gradle wrapper not found in {repo_name}. Skipping build.", "ERROR")
                build_success = False
                failed_repos.append(repo_name)
                continue

            # Use shell=False to avoid shell interpretation issues
            # This call blocks until the build completes
            result = run_command(build_command, cwd=repo_path, env=build_env, use_shell=False)

            if result.returncode == 0:
                log(f"✓ Build succeeded for {repo_name}", "SUCCESS")
            else:
                log(f"✗ Build failed for {repo_name} with exit code {result.returncode}", "ERROR")
                log(f"Skipping PR creation for {repo_name} due to build failure", "WARNING")
                build_success = False
                failed_repos.append(repo_name)

        if changes_done and build_success:
            pr_link = commit_and_push_changes(
                repo_name, repo_path, branch_name, args.pr_title, args.commit_message, args.force_push)
            if pr_link:
                pr_links.append(pr_link)
                log(f"✓ Successfully completed {repo_name}", "SUCCESS")
            else:
                log(f"⚠ Completed {repo_name} (no changes to commit)", "WARNING")
        elif not build_success:
            log(f"✗ Failed to process {repo_name} (build failed)", "ERROR")
        else:
            log(f"⚠ No changes made to {repo_name}", "WARNING")

        print("="*80 + "\n")


def commit_and_push_changes(repo_name, repo_path, branch_name, pr_title, commit_message, force_push):
    """Commits and pushes the changes to the repository."""
    try:
        # Check if there are any changes to commit
        run_command(["git", "add", "."], cwd=repo_path, check=True)

        # Check git status to see if there are staged changes
        status_result = run_command(["git", "status", "--porcelain"], cwd=repo_path, capture_output=True)

        if not status_result.stdout.strip():
            log(f"No changes to commit for {repo_name}. Skipping commit and push.", "WARNING")
            return None

        log(f"Changes detected for {repo_name}. Committing and pushing...")
        run_command(["git", "commit", "-m", commit_message], cwd=repo_path, check=True)

        if force_push:
            run_command(["git", "push", "origin", branch_name, "--force"], cwd=repo_path, check=True)
        else:
            run_command(["git", "push", "origin", branch_name], cwd=repo_path, check=True)

        pr_link = create_or_update_pull_request(repo_name, branch_name, pr_title)
        return pr_link
    except subprocess.CalledProcessError as e:
        # Fix #4: e.stderr is None when capture_output was not set; fall back to str(e)
        log(f"Failed to commit and push changes for {repo_name}: {e.stderr or str(e)}", "ERROR")
        return None


def create_or_update_pull_request(repo_name, branch_name, pr_title):
    """Creates a new PR if one doesn't exist, or updates the existing PR."""
    existing_pr = check_existing_pr(repo_name, branch_name)
    if existing_pr:
        log(f"Updating existing PR: {existing_pr}", "INFO")
        return existing_pr

    log(f"Creating pull request for {repo_name}...", "INFO")
    try:
        gh_env = {**os.environ, "GH_TOKEN": os.getenv("packagePAT", "")}
        result = run_command([
            "gh", "pr", "create",
            "--repo", f"{BALLERINA_ORG}/{repo_name}",
            "--head", branch_name,
            "--title", f"[Automated] {pr_title}",
            "--body", ""
        ], capture_output=True, env=gh_env, check=True)
        pr_link = result.stdout.strip()
        log(f"PR created: {pr_link}", "SUCCESS")
        return pr_link
    except subprocess.CalledProcessError as e:
        log(f"Failed to create PR for {repo_name}: {e.stderr or str(e)}", "ERROR")
        return None


def check_existing_pr(repo_name, branch_name):
    """Checks if a PR already exists for the branch."""
    try:
        gh_env = {**os.environ, "GH_TOKEN": os.getenv("packagePAT", "")}
        result = run_command([
            "gh", "pr", "list",
            "--repo", f"{BALLERINA_ORG}/{repo_name}",
            "--head", branch_name,
            "--json", "url"
        ], capture_output=True, env=gh_env, check=True)
        pr_data = json.loads(result.stdout)
        if pr_data:
            return pr_data[0]["url"]
    except subprocess.CalledProcessError as e:
        log(f"Failed to check existing PRs for {repo_name}: {e.stderr or str(e)}", "ERROR")
    return None


def clone_and_checkout(repo_name, repo_path, hard_reset, branch_name):
    repo_link = f"{BALLERINA_ORG_URL}/{repo_name}.git"
    # Fix #9: derive clone_root from repo_path to avoid os.chdir side effect
    clone_root = os.path.dirname(repo_path)

    if os.path.exists(repo_path):
        log(f"Repository {repo_name} already exists.")
        run_command(["git", "fetch", "origin"], cwd=repo_path, check=True)
    else:
        log(f"Cloning repository {repo_name}...")
        # Fix #9: pass cwd=clone_root so the working directory is not mutated globally
        run_command(["git", "clone", repo_link, "--depth", "1"], cwd=clone_root, check=True)

    checkout_branch(repo_path, branch_name)
    if hard_reset:
        default_branch = get_default_branch(repo_path)
        reset_branch(repo_path, branch_name, default_branch)


def checkout_branch(repo_path, branch_name):
    """Checks out the branch in the repository."""
    # Check if branch exists on remote
    if is_remote_branch_exists(repo_path, branch_name):
        log(f"Branch {branch_name} exists on remote. Checking out and pulling latest changes...")
        if is_branch_exists(repo_path, branch_name):
            # Local branch exists, just checkout and pull
            run_command(["git", "checkout", branch_name], cwd=repo_path, check=True)
            run_command(["git", "pull", "origin", branch_name], cwd=repo_path, check=True)
        else:
            # Local branch doesn't exist, create it from remote
            run_command(["git", "checkout", "-b", branch_name, f"origin/{branch_name}"], cwd=repo_path, check=True)
    elif is_branch_exists(repo_path, branch_name):
        # Branch exists locally but not on remote
        run_command(["git", "checkout", branch_name], cwd=repo_path, check=True)
    else:
        # Branch doesn't exist locally or on remote, create new
        log(f"Branch {branch_name} does not exist. Creating a new branch")
        run_command(["git", "checkout", "-b", branch_name], cwd=repo_path, check=True)


def is_branch_exists(repo_path, branch_name):
    """Checks if the branch exists locally in the repository."""
    result = run_command(["git", "branch", "--list", branch_name], cwd=repo_path, capture_output=True)
    return result.stdout.strip() != ''


def is_remote_branch_exists(repo_path, branch_name):
    """Checks if the branch exists on the remote repository."""
    # Fix #12: removed redundant git fetch — clone_and_checkout already fetches before calling this
    result = run_command(["git", "branch", "-r", "--list", f"origin/{branch_name}"], cwd=repo_path, capture_output=True)
    return result.stdout.strip() != ''


def get_default_branch(repo_path):
    """Returns the default branch of the repository."""
    result = run_command(["git", "symbolic-ref", "refs/remotes/origin/HEAD"], cwd=repo_path, capture_output=True)
    # Fix #1: capture_output=True sets text=True, so stdout is already a str — no .decode() needed
    return result.stdout.strip().split("/")[-1]


def reset_branch(repo_path, branch_name, default_branch):
    """Resets the branch to the remote default if hard-reset is enabled."""
    try:
        run_command(["git", "reset", "--hard", f"origin/{default_branch}"], cwd=repo_path, check=True)
        log(f"Branch {branch_name} has been reset to origin/{default_branch}.", "SUCCESS")
    except subprocess.CalledProcessError as e:
        # Fix #4: e.stderr is None when capture_output was not set; fall back to str(e)
        log(f"Failed to reset branch {branch_name}: {e.stderr or str(e)}", "ERROR")


def apply_changes(repo_name, repo_path, changes, args):
    """Applies the changes to the repository."""
    changes_made = False
    # Fix #10 + #11: keyword lists are loaded once per unique path and passed down,
    # removing the global KEYWORDS_LIST and avoiding repeated file reads across repos
    keywords_cache = {}

    for change in changes:
        # Fix #17: renamed 'type' to 'change_type' to avoid shadowing the builtin
        change_type = change.get("type", "")
        if change_type == ChangeType.ADD.value:
            changes_made = add_file(
                repo_name, change, repo_path) or changes_made
        elif change_type == ChangeType.REMOVE.value:
            changes_made = remove_file(
                repo_name, change, repo_path) or changes_made
        elif change_type == ChangeType.MODIFY.value:
            changes_made = modify_file(
                repo_name, change, repo_path) or changes_made
        elif change_type == ChangeType.REGEX_REPLACE.value:
            changes_made = regex_replace_file(
                repo_name, change, repo_path) or changes_made
        elif change_type == ChangeType.RENAME.value:
            changes_made = rename_file(
                repo_name, change, repo_path) or changes_made
        elif change_type == ChangeType.KEYWORD_UPDATE.value:
            kl_path = change.get("keyword_list")
            if kl_path not in keywords_cache:
                keywords_cache[kl_path] = read_keyword_list(kl_path)
            changes_made = update_keywords(
                repo_name, change, repo_path, args, keywords_cache[kl_path]) or changes_made
    return changes_made


def add_file(repo_name, change, repo_path):
    """Adds the file to the repository."""
    source_file = change.get("source_file")
    if not os.path.exists(source_file):
        log(f"Source file {source_file} does not exist in {repo_name}", "ERROR")
        return False
    destination_file = change.get("destination_file")
    destination_path = os.path.join(repo_path, destination_file)
    # Fix #6: use shutil.copy2 instead of subprocess ["cp"] for portability
    shutil.copy2(source_file, destination_path)
    return True


def remove_file(repo_name, change, repo_path):
    """Removes the file from the repository."""
    destination_file = change.get("destination_file")
    destination_path = os.path.join(repo_path, destination_file)

    if os.path.exists(destination_path):
        # Fix #7: use os.remove instead of subprocess ["rm"] for portability
        os.remove(destination_path)
        log(f"Removed file {destination_path} from {repo_name}.", "SUCCESS")
        return True
    log(f"File {destination_path} does not exist in {repo_name}.", "WARNING")
    return False


def modify_file(repo_name, change, repo_path):
    """Modifies the file in the repository."""
    destination_file = change.get("destination_file")
    destination_path = os.path.join(repo_path, destination_file)
    replace_with = change.get("replace_with", "")
    replace = change.get("replace")
    if os.path.exists(destination_path):
        return replace_content_by_line(destination_path, replace, replace_with)
    log(f"File {destination_file} does not exist in {repo_name}.", "WARNING")
    return False


def regex_replace_file(repo_name, change, repo_path):
    """Replaces the content in the file using regex."""
    destination_file = change.get("destination_file")
    destination_path = os.path.join(repo_path, destination_file)
    pattern = change.get("pattern")
    replacement = change.get("replacement", "")

    if not os.path.exists(destination_path):
        log(f"File {destination_file} does not exist in {repo_name}.", "WARNING")
        return False

    changed = False
    with open(destination_path, "r", encoding="utf-8") as f:
        content = f.readlines()

    new_content = []
    for line in content:
        # Fix #18: re.search matches anywhere in the line; re.match only matches at the start
        if re.search(pattern, line):
            line = re.sub(pattern, replacement, line)
            changed = True
            if line.strip() == "":
                continue
        new_content.append(line)

    # Fix #2: log and return True only when the file was actually modified
    if changed:
        with open(destination_path, "w", encoding="utf-8", newline='\n') as f:
            f.writelines(new_content)
            f.flush()
            os.fsync(f.fileno())
        log(f"Modified file {destination_path}; Replaced {pattern} with {replacement}.", "SUCCESS")
        return True

    log(f"No matches found in {destination_file} for pattern '{pattern}'.", "WARNING")
    return False


def replace_content_by_line(file_path, replace, replace_with):
    """Replaces the content in the file line by line."""
    changed = False
    with open(file_path, "r", encoding="utf-8") as f:
        lines = f.readlines()
    with open(file_path, "w", encoding="utf-8", newline='\n') as f:
        for line in lines:
            if replace in line:
                f.write(replace_with)
                changed = True
            else:
                f.write(line)
        f.flush()
        os.fsync(f.fileno())
    if changed:
        log(f"Modified file {file_path}; Replaced {replace} with {replace_with}.", "SUCCESS")
    return changed


def rename_file(repo_name, change, repo_path):
    """Renames the file in the repository."""
    source_file = os.path.join(repo_path, change.get("source_file"))
    if not os.path.exists(source_file):
        log(f"Source file {source_file} does not exist in {repo_name}", "ERROR")
        return False
    new_name = change.get("new_name")
    destination_path = os.path.join(repo_path, new_name)
    os.rename(source_file, destination_path)
    return True


def update_keywords(repo_name, change, repo_path, args, keywords_list):
    """Updates the keywords"""
    bal_toml_file = os.path.join(repo_path, "build-config", "resources", "Ballerina.toml")
    if not os.path.exists(bal_toml_file):
        log(f"Ballerina.toml file does not exist in {repo_name}. Path: {bal_toml_file}", "ERROR")
        return False
    try:
        # Fix #17: renamed 'type' to 'kw_type' to avoid shadowing the builtin
        vendor, area, kw_type = get_keywords(repo_name, keywords_list)
        log(f"Retrieved keywords for \"{repo_name}\": Vendor: \"{vendor}\", Area: \"{area}\", Type: \"{kw_type}\"", "INFO")
        if not (vendor or area or kw_type):
            log(f"Keywords are not found for \"{repo_name}\"", "ERROR")
            # Fix #3: was bare 'return' (returned None); now consistently returns False
            return False
        update_keywords_in_bal_toml(bal_toml_file, [vendor, area, kw_type], args)
    except (AttributeError) as e:
        log(f"Failed to read keywords: {e}", "ERROR")

    return True


def update_keywords_in_bal_toml(ballerina_toml_file_path, updated_keywords, args):
    # CRITICAL: Use explicit UTF-8 encoding to ensure consistency across environments (macOS Python -> Docker)
    with open(ballerina_toml_file_path, "r", encoding="utf-8") as f:
        lines = f.readlines()
    updated_lines = []
    for line in lines:
        original_line = line
        line = line.strip()
        if line.startswith("keywords"):
            new_keywords = get_updated_keywords(line, updated_keywords[0], updated_keywords[1], updated_keywords[2], args.remove_existing_tags)
            new_keywords_string = "keywords = [" + ", ".join(new_keywords) + "]\n"
            log(f"Keywords found: {line.strip()}")
            updated_lines.append(new_keywords_string)
            log(f"Keywords updated: {new_keywords_string}")
            continue
        updated_lines.append(original_line)
    if args.dry_run:
        return

    # Write the file with explicit UTF-8 encoding and Unix line endings
    # This ensures Docker containers can read the file correctly
    with open(ballerina_toml_file_path, "w", encoding="utf-8", newline='\n') as f:
        f.writelines(updated_lines)
        f.flush()
        os.fsync(f.fileno())

    # Update file modification time to ensure Gradle detects the change
    # Fix #8: removed the over-engineered subprocess/cat verification retry loop —
    # fsync + utime is sufficient to guarantee durability and mtime-based detection
    os.utime(ballerina_toml_file_path, None)


def get_updated_keywords(keywords_string, vendor, area, kw_type, remove_existing_tags=False):
    new_keywords = []
    keywords = keywords_string.split("=")[1].replace("[", "").replace("]", "").replace("\"", "").replace("'", "").split(",")

    if remove_existing_tags:
        log("Removing existing keywords and replacing with registry values.", "INFO")
    else:
        # Extract the actual values from the formatted keywords (e.g., "Vendor/Apache" -> "Apache")
        vendor_value = vendor.split("/")[1] if "/" in vendor else ""
        area_value = area.split("/")[1] if "/" in area else ""
        # Fix #17: renamed 'type' to 'kw_type'
        type_value = kw_type.split("/")[1] if "/" in kw_type else ""

        for keyword in keywords:
            keyword = keyword.strip()

            # Check for vendor keyword (case-insensitive)
            if keyword.lower().startswith("vendor/") or keyword.lower() == vendor_value.lower():
                log(f"Found Vendor Tag: \"{keyword}\"; Will be replaced with \"{vendor}\"", "WARNING")
                continue

            # Check for area keyword (case-insensitive)
            if keyword.lower().startswith("area/") or keyword.lower() == area_value.lower():
                log(f"Found Area Tag: \"{keyword}\"; Will be replaced with \"{area}\"", "WARNING")
                continue

            # Check for type keyword (case-insensitive)
            if keyword.lower().startswith("type/") or keyword.lower() == type_value.lower():
                log(f"Found Type Tag: \"{keyword}\"; Will be replaced with \"{kw_type}\"", "WARNING")
                continue

            new_keywords.append(f"\"{keyword}\"")

    new_keywords.append(f"\"{vendor}\"")
    new_keywords.append(f"\"{area}\"")
    new_keywords.append(f"\"{kw_type}\"")
    return new_keywords


def get_keywords(repo_name, keywords_list):
    if not keywords_list:
        # If the keywords list is empty, reading the keywords from the file failed. Therefore, exit
        return "", "", ""

    connector_name = repo_name.split("-")[-1]
    try:
        connector_keywords = keywords_list[connector_name]
        log(f"Keywords for repo {repo_name}: {connector_keywords}", "INFO")

        # Get formatted keywords from the dataclass
        vendor = connector_keywords.get_formatted_vendor()
        area = connector_keywords.get_formatted_area()
        # Fix #17: renamed 'type' to 'kw_type'
        kw_type = connector_keywords.get_formatted_type()

    except KeyError as e:
        log(f"Failed to retrieve the keywords for repo {repo_name}: {e}", "ERROR")
        return "", "", ""
    return vendor, area, kw_type


def read_keyword_list(keyword_list_file_path):
    """Reads and returns the keywords list from the given file path."""
    log(f"Reading the keywords list file {keyword_list_file_path}", "INFO")

    if not os.path.exists(keyword_list_file_path):
        log(f"Keywords list file not found at location \"{keyword_list_file_path}\"", "ERROR")
        return {}
    try:
        with open(keyword_list_file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            # Fix #10: return the dict instead of mutating a global variable
            keywords_list = {
                key: ConnectorKeywords(
                    name=value.get("name", ""),
                    area=value.get("area", ""),
                    vendor=value.get("vendor", ""),
                    type=value.get("type", "")
                )
                for key, value in data.items()
            }
            log(f"Loaded {len(keywords_list)} connector keywords", "SUCCESS")
            return keywords_list
    except (FileNotFoundError, json.JSONDecodeError) as e:
        log(f"Error reading JSON file: {e}", "ERROR")
        return {}


def set_ballerina_version(repo_path):
    bal_version = get_ballerina_version(repo_path)

    if bal_version:
        log(f"Using Ballerina version: {bal_version}", "INFO")
        result = run_command(["sudo", "bal", "dist", "use", bal_version], capture_output=True)
        if result.returncode == 0:
            log(f"Ballerina version set to {bal_version}", "SUCCESS")
            verify_ballerina_version(bal_version)
        else:
            log(f"Ballerina version {bal_version} not found locally: {result.stderr}", "WARNING")
            log(f"Installing Ballerina version {bal_version}...", "INFO")
            log("This may require sudo password...", "INFO")
            install_result = run_command(["sudo", "bal", "dist", "pull", bal_version])
            if install_result.returncode == 0:
                log(f"Ballerina version {bal_version} pulled successfully.", "SUCCESS")
                # Now set the pulled version as active
                use_result = run_command(["sudo", "bal", "dist", "use", bal_version], capture_output=True)
                if use_result.returncode == 0:
                    log(f"Ballerina version set to {bal_version}", "SUCCESS")
                    verify_ballerina_version(bal_version)
                else:
                    log(f"Failed to set Ballerina version {bal_version}: {use_result.stderr}", "ERROR")
            else:
                log(f"Failed to pull Ballerina version {bal_version}", "ERROR")


def verify_ballerina_version(expected_version):
    """Verifies that the active Ballerina version matches the expected version."""
    result = run_command(["bal", "version"], capture_output=True)
    if result.returncode == 0:
        # Extract version from output (typically "Ballerina 2201.12.0")
        output = result.stdout.strip()
        if expected_version in output:
            log(f"Verified Ballerina version: {output}", "SUCCESS")
        else:
            log(f"Warning: Expected version {expected_version} but got {output}", "WARNING")
    else:
        log("Could not verify Ballerina version", "WARNING")


def get_ballerina_version(repo_path):
    """ Checks the Ballerina Version in the gradle.properties file. """
    log("Reading Ballerina version from gradle.properties file...", "INFO")
    try:
        with open(os.path.join(repo_path, "gradle.properties"), "r", encoding="utf-8") as f:
            log("Opened gradle.properties file successfully.", "INFO")
            for line in f:
                if line.startswith("ballerinaLangVersion"):
                    result = line.split("=")[1].strip()
                    log(f"Found Ballerina version: {result}", "INFO")
                    return result
    except FileNotFoundError:
        log("gradle.properties file not found. Using default Ballerina version.", "WARNING")
    return ""


def parse_changes(changes):
    """Validates the changes."""
    for change in changes:
        # Fix #16 + #17: use ChangeType enum values; renamed 'type' to 'change_type'
        change_type = change.get("type", "")
        if change_type not in ChangeType.values():
            log(f"Invalid change type: {change_type}", "ERROR")
            return False
        if change_type == ChangeType.ADD.value:
            if not change.get("source_file"):
                log("The 'source_file' field is required for 'add' changes.", "ERROR")
                return False
            if not change.get("destination_file"):
                log("The 'destination_file' field is required for 'add' changes.", "ERROR")
                return False
        elif change_type == ChangeType.REMOVE.value:
            if not change.get("destination_file"):
                log("The 'destination_file' field is required for 'remove' changes.", "ERROR")
                return False
        elif change_type == ChangeType.MODIFY.value:
            if not change.get("destination_file"):
                log("The 'destination_file' field is required for 'modify' changes.", "ERROR")
                return False
            if not change.get("replace"):
                log("The 'replace' field is required for 'modify' changes.", "ERROR")
                return False
        elif change_type == ChangeType.REGEX_REPLACE.value:
            if not change.get("destination_file"):
                log("The 'destination_file' field is required for 'regex_replace' changes.", "ERROR")
                return False
            if not change.get("pattern"):
                log("The 'pattern' field is required for 'regex_replace' changes.", "ERROR")
                return False
        elif change_type == ChangeType.RENAME.value:
            if not change.get("source_file"):
                log("The 'source_file' field is required for 'rename' changes.", "ERROR")
                return False
            if not change.get("new_name"):
                log("The 'new_name' field is required for 'rename' changes.", "ERROR")
                return False
        elif change_type == ChangeType.KEYWORD_UPDATE.value:
            if not change.get("keyword_list"):
                log("The 'keyword_list' field is required for 'keyword_update' changes.", "ERROR")
                return False

    return True


def parse_arguments():
    """Parses command-line arguments with named flags."""
    parser = argparse.ArgumentParser(
        description="Process JSON file for repository names and apply changes.")
    parser.add_argument("--repository-list", required=True,
                        help="Path to the JSON file containing repository list.")
    parser.add_argument("--clone-root", required=True,
                        help="Root directory where repositories should be cloned.")
    parser.add_argument("--hard-reset", action="store_true",
                        help="If set, hard reset repositories to their default branch.")
    parser.add_argument(
        "--changes-file", required=True, help="Path to the JSON file containing changes.")
    parser.add_argument(
        "--branch-name", help="Branch name to checkout or create.")
    parser.add_argument("--pr-title", required=True,
                        help="Title for the pull requests.")
    parser.add_argument("--force-push", action="store_true",
                        help="If set, force push the changes to the repository.")
    parser.add_argument("--build", action="store_true",
                        help="If set, build the repositories after applying changes.")
    parser.add_argument("--build-command", default="./gradlew clean build", help="Build command to run.")
    parser.add_argument("--commit-message", default="Update files",
                        help="Commit message for the changes.")
    parser.add_argument("--dry-run", action="store_true",
                        help="If set, only print the changes, no PR will be sent", default=False)
    parser.add_argument("--remove-existing-tags", action="store_true",
                        help="If set, removes existing keywords before adding new ones from the registry. "
                             "Only valid for 'keyword_update' changes.", default=False)
    return parser.parse_args()


def main():
    args = parse_arguments()

    repo_names = get_repo_names(args.repository_list)
    changes = get_changes(args.changes_file)
    pr_links = []
    failed_repos = []

    if not changes:
        log("No changes found in the changes file. Exiting...", "WARNING")
        return

    is_changes_valid = parse_changes(changes)
    if not is_changes_valid:
        log("Invalid changes found in the changes file. Exiting...", "ERROR")
        return

    if args.remove_existing_tags:
        non_keyword_changes = [c for c in changes if c.get("type") != ChangeType.KEYWORD_UPDATE.value]
        if non_keyword_changes:
            log("The '--remove-existing-tags' flag is only allowed when all changes are of type 'keyword_update'.", "ERROR")
            return

    try:
        if repo_names:
            process_repos(repo_names, changes, args, pr_links, failed_repos)
    except Exception as e:
        log(f"An unexpected error occurred: {e}", "ERROR")

    print("\n" + "="*80)
    log("BATCH PROCESSING SUMMARY", "INFO")
    print("="*80)

    if pr_links:
        log(f"Successfully created {len(pr_links)} pull request(s):", "SUCCESS")
        for pr_link in pr_links:
            print(f"  {pr_link}")
    else:
        if not args.dry_run:
            log("No pull requests were created.", "WARNING")
        else:
            log("Dry run completed - no changes were committed.", "INFO")

    # Fix #15: report failed repos so the user knows what to investigate
    if failed_repos:
        log(f"Failed repositories ({len(failed_repos)}):", "ERROR")
        for repo in failed_repos:
            print(f"  - {repo}")

    print("="*80)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("\n\nOperation interrupted by user (Ctrl+C). Exiting gracefully...", "WARNING")
        exit(0)
