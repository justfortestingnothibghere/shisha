
import os
import sys
import json
import shutil
import subprocess
import tempfile
import platform
from pathlib import Path

APP = "GITHUB REPOSITORY MANAGER"
VERSION = "2.0"

# ---------------- CONFIGURATION ----------------

def clear():
    os.system("cls" if os.name == "nt" else "clear")


def pause():
    input("\nPress Enter to continue...")


def banner():
    print("=" * 52)
    print(f"       {APP} v{VERSION}")
    print("=" * 52)


def command_exists(name):
    return shutil.which(name) is not None


def execute(cmd, cwd=None, check=True, capture=True):
    try:
        return subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            text=True,
            capture_output=capture,
            check=check,
            timeout=300
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("Operation timed out. Check your internet connection.")
    except FileNotFoundError:
        raise RuntimeError(f"Required command not found: {cmd[0]}")
    except subprocess.CalledProcessError as e:
        message = (e.stderr or e.stdout or "").strip()
        raise RuntimeError(message or f"Command failed: {cmd[0]}")


def ask_yes_no(question, default=False):
    suffix = "Y/n" if default else "y/N"
    answer = input(f"{question} ({suffix}): ").strip().lower()

    if not answer:
        return default

    return answer in ("y", "yes")


# ---------------- AUTO INSTALLATION ----------------

def install_dependencies():
    missing = [
        name for name in ("git", "gh")
        if not command_exists(name)
    ]

    if not missing:
        return True

    print("\nMissing dependencies:", ", ".join(missing))

    system = platform.system().lower()

    if "termux" in os.environ.get("PREFIX", "").lower():
        package_manager = "pkg"
    elif system == "windows":
        package_manager = (
            "winget" if command_exists("winget")
            else "choco" if command_exists("choco")
            else None
        )
    elif system == "darwin":
        package_manager = "brew" if command_exists("brew") else None
    else:
        package_manager = next(
            (p for p in ("apt-get", "dnf", "pacman", "zypper")
             if command_exists(p)),
            None
        )

    if not package_manager:
        print("\nAutomatic installation is unavailable.")
        print("Please install Git and GitHub CLI manually.")
        print("Git: https://git-scm.com/")
        print("GitHub CLI: https://cli.github.com/")
        return False

    if not ask_yes_no("Install missing dependencies automatically?"):
        return False

    if package_manager == "pkg":
        cmd = ["pkg", "install", "-y"] + missing

    elif package_manager == "apt-get":
        if os.geteuid() != 0:
            cmd = ["sudo", "apt-get", "install", "-y"] + missing
        else:
            cmd = ["apt-get", "install", "-y"] + missing

    elif package_manager == "dnf":
        cmd = ["sudo", "dnf", "install", "-y"] + missing

    elif package_manager == "pacman":
        cmd = ["sudo", "pacman", "-S", "--noconfirm"] + missing

    elif package_manager == "zypper":
        cmd = ["sudo", "zypper", "--non-interactive", "install"] + missing

    elif package_manager == "brew":
        cmd = ["brew", "install"] + missing

    elif package_manager == "winget":
        cmd = []
        for name in missing:
            package = {
                "git": "Git.Git",
                "gh": "GitHub.cli"
            }[name]
            try:
                execute([
                    "winget", "install", "--id", package,
                    "--exact", "--accept-package-agreements",
                    "--accept-source-agreements"
                ], capture=False)
            except RuntimeError as e:
                print(e)
                return False

    elif package_manager == "choco":
        cmd = ["choco", "install", "-y"] + missing

    else:
        return False

    if cmd:
        try:
            execute(cmd, capture=False)
        except RuntimeError as e:
            print("\nInstallation failed:", e)
            return False

    # Refresh command lookup after installation.
    if os.name == "nt":
        os.environ["PATH"] = os.environ.get("PATH", "")

    missing = [
        name for name in ("git", "gh")
        if not command_exists(name)
    ]

    if missing:
        print("\nStill missing:", ", ".join(missing))
        print("Restart Termux/terminal if necessary.")
        return False

    print("\nDependencies installed successfully!")
    return True


# ---------------- GITHUB AUTHENTICATION ----------------

def get_username():
    result = execute([
        "gh", "api", "user", "--jq", ".login"
    ])
    return result.stdout.strip()


def login():
    result = execute(
        ["gh", "auth", "status"],
        check=False
    )

    if result.returncode == 0:
        try:
            username = get_username()
            print(f"\nLogged in as: {username}")
            return username
        except RuntimeError:
            pass

    print("\nGitHub authentication required.")
    print("A browser/device login will be started.")

    try:
        execute(
            ["gh", "auth", "login"],
            capture=False
        )
        return get_username()
    except RuntimeError as e:
        print("\nLogin failed:", e)
        return None


def logout():
    if ask_yes_no("Are you sure you want to logout?"):
        try:
            execute(["gh", "auth", "logout"], capture=False)
            print("Logged out successfully.")
        except RuntimeError as e:
            print("Logout error:", e)


# ---------------- INPUT HELPERS ----------------

def repository_name():
    name = input("\nRepository name: ").strip()

    if not name or "/" in name or "\\" in name:
        print("Invalid repository name.")
        return None

    return name


def directory_path():
    value = input(
        "\nDirectory path (Enter = current directory): "
    ).strip()

    path = Path(value or ".").expanduser()

    try:
        path = path.resolve(strict=True)
    except OSError:
        print("Invalid directory path.")
        return None

    if not path.is_dir():
        print("Path is not a directory.")
        return None

    return path


def repository_exists(username, repo):
    result = execute(
        ["gh", "repo", "view", f"{username}/{repo}"],
        check=False
    )
    return result.returncode == 0


# ---------------- CREATE REPOSITORY ----------------

def create_repository(username):
    repo = repository_name()

    if not repo:
        return

    if repository_exists(username, repo):
        print("Repository already exists!")
        return

    source = directory_path()

    if source is None:
        return

    print("\nVisibility:")
    print("1. Public")
    print("2. Private")

    visibility = input("Select: ").strip()
    visibility = "public" if visibility == "1" else "private"

    print(f"\nRepository: {username}/{repo}")
    print(f"Source: {source}")
    print(f"Visibility: {visibility}")

    if not ask_yes_no("Create this repository?"):
        print("Cancelled.")
        return

    try:
        execute([
            "gh", "repo", "create",
            f"{username}/{repo}",
            f"--{visibility}"
        ], capture=False)

        print("\nRepository created!")
        synchronize(
            username, repo, source,
            create_mode=True
        )

    except RuntimeError as e:
        print("\nCreate error:", e)


# ---------------- FILE SELECTION ----------------

def safe_relative_path(value):
    value = value.strip().strip('"').strip("'")

    if not value:
        return None

    path = Path(value)

    if path.is_absolute() or ".." in path.parts:
        return None

    if ".git" in path.parts:
        return None

    return path


def copy_selected(source, destination):
    print("\nEnter file/folder paths relative to source.")
    print("Separate multiple paths with commas.")
    print("Example: index.html, assets, src/app.py")

    values = input("\nPaths: ").strip()

    if not values:
        print("Nothing selected.")
        return False

    for value in values.split(","):
        relative = safe_relative_path(value)

        if relative is None:
            print(f"Invalid path: {value}")
            return False

        src = source / relative
        dst = destination / relative

        if not src.exists() or src.is_symlink():
            print(f"File/folder not found: {relative}")
            return False

        if src.is_dir():
            for root, dirs, files in os.walk(src, followlinks=False):
                dirs[:] = [
                    d for d in dirs
                    if d != ".git" and
                    not (Path(root) / d).is_symlink()
                ]

                for filename in files:
                    item = Path(root) / filename

                    if item.is_symlink():
                        continue

                    rel = item.relative_to(source)
                    target = destination / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, target)

        elif src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

        else:
            print(f"Unsupported file type: {relative}")
            return False

    return True


# ---------------- DIRECTORY SYNC ----------------

def copy_everything(source, destination):
    copied = 0
    skipped = 0

    for item in source.iterdir():
        if item.name == ".git":
            continue

        target = destination / item.name

        if item.is_symlink():
            skipped += 1
            continue

        if item.is_dir():
            shutil.copytree(item, target)
            copied += 1

        elif item.is_file():
            shutil.copy2(item, target)
            copied += 1

    print(f"Top-level items copied: {copied}")
    if skipped:
        print(f"Symlinks skipped: {skipped}")


def exact_sync(source, destination):
    print("\nWARNING: Exact Sync replaces repository contents.")
    print("Remote files not present locally will be deleted.")
    print("Git history and .git directory will be preserved.")

    if not ask_yes_no("Continue with exact synchronization?"):
        return False

    for item in destination.iterdir():
        if item.name == ".git":
            continue

        if item.is_symlink() or item.is_file():
            item.unlink()
        elif item.is_dir():
            shutil.rmtree(item)

    copy_everything(source, destination)
    return True


# ---------------- GIT OPERATIONS ----------------

def git_config(workspace, username):
    execute([
        "git", "config", "user.name", "GitHub Repository Manager"
    ], cwd=workspace)

    execute([
        "git", "config", "user.email",
        f"{username}@users.noreply.github.com"
    ], cwd=workspace)


def synchronize(username, repo, source, create_mode=False):
    source = source.resolve()

    if not create_mode and source == Path("/"):
        print("Invalid source directory.")
        return

    with tempfile.TemporaryDirectory(prefix="gh_manager_") as temp:
        workspace = Path(temp) / "repository"

        try:
            remote = f"https://github.com/{username}/{repo}.git"

            if create_mode:
                workspace.mkdir()

                execute(
                    ["git", "init", "-b", "main"],
                    cwd=workspace
                )

                execute(
                    ["git", "remote", "add", "origin", remote],
                    cwd=workspace
                )

                branch = "main"

            else:
                print("\nCloning repository...")

                execute([
                    "gh", "repo", "clone",
                    f"{username}/{repo}",
                    str(workspace)
                ])

                branch_result = execute(
                    ["git", "branch", "--show-current"],
                    cwd=workspace
                )

                branch = branch_result.stdout.strip() or "main"

                if not (workspace / ".git").exists():
                    raise RuntimeError("Repository clone failed.")

            print("\nUpload modes:")
            print("1. Upload ALL files and folders (Exact Sync)")
            print("2. Upload ONLY selected files/folders")

            mode = input("\nSelect mode: ").strip()

            if mode == "1":
                if not exact_sync(source, workspace):
                    return

            elif mode == "2":
                if not copy_selected(source, workspace):
                    return

            else:
                print("Invalid selection.")
                return

            git_config(workspace, username)

            execute(
                ["git", "add", "-A"],
                cwd=workspace
            )

            changes = execute(
                ["git", "status", "--porcelain"],
                cwd=workspace
            ).stdout.strip()

            if not changes:
                print("\nNo changes detected. Repository is already updated.")
                return

            print("\nChanges detected:")
            print(changes[:5000])

            if not ask_yes_no("Commit and upload these changes?"):
                print("Upload cancelled.")
                return

            execute([
                "git", "commit", "-m",
                "Update via GitHub Repository Manager"
            ], cwd=workspace)

            print("\nUploading to GitHub...")

            execute([
                "git", "push", "-u", "origin",
                f"HEAD:{branch}"
            ], cwd=workspace, capture=False)

            print("\nSUCCESS! Repository updated.")
            print(f"https://github.com/{username}/{repo}")

        except RuntimeError as e:
            print("\nSYNC ERROR:", e)
            print("\nCheck your internet, repository permissions and GitHub login.")

        except OSError as e:
            print("\nFILE ERROR:", e)


# ---------------- REPOSITORY INFORMATION ----------------

def list_repositories(username):
    try:
        result = execute([
            "gh", "repo", "list", username,
            "--limit", "100",
            "--json", "name,visibility,description"
        ])

        repos = json.loads(result.stdout)

        if not repos:
            print("No repositories found.")
            return

        print("\nYOUR REPOSITORIES")
        print("-" * 52)

        for i, repo in enumerate(repos, 1):
            print(f"{i}. {repo['name']}")
            print(f"   Visibility: {repo['visibility']}")
            if repo.get("description"):
                print(f"   Description: {repo['description']}")

        print(f"\nTotal: {len(repos)}")

    except (RuntimeError, json.JSONDecodeError) as e:
        print("Repository list error:", e)


def repository_information(username):
    repo = repository_name()

    if not repo:
        return

    try:
        result = execute([
            "gh", "repo", "view",
            f"{username}/{repo}",
            "--json",
            "name,url,visibility,description,defaultBranchRef"
        ])

        info = json.loads(result.stdout)

        print("\nREPOSITORY INFORMATION")
        print("-" * 40)

        for key, value in info.items():
            print(f"{key}: {value}")

    except (RuntimeError, json.JSONDecodeError) as e:
        print("Information error:", e)


# ---------------- DELETE REPOSITORY ----------------

def delete_repository(username):
    repo = repository_name()

    if not repo:
        return

    full_name = f"{username}/{repo}"

    if not repository_exists(username, repo):
        print("Repository does not exist or is inaccessible.")
        return

    print("\nDANGER: PERMANENT DELETION")
    print(f"Repository: {full_name}")
    print("All repository contents and history will be deleted.")

    confirmation = input(
        f"\nType DELETE {repo} to confirm: "
    ).strip()

    if confirmation != f"DELETE {repo}":
        print("Deletion cancelled.")
        return

    try:
        execute([
            "gh", "repo", "delete",
            full_name,
            "--yes"
        ], capture=False)

        print("\nRepository deleted successfully!")

    except RuntimeError as e:
        print("Delete error:", e)


# ---------------- MAIN MENU ----------------

def main():
    if not install_dependencies():
        print("\nRequired tools are unavailable.")
        pause()
        return

    clear()
    banner()

    username = login()

    if not username:
        pause()
        return

    while True:
        clear()
        banner()

        print(f"\nGitHub Account: {username}")
        print("-" * 52)

        print("1.  Create New Repository")
        print("2.  Update Existing Repository")
        print("3.  Delete Repository")
        print("4.  List My Repositories")
        print("5.  Repository Information")
        print("6.  Account Information")
        print("7.  Logout")
        print("0.  Exit")

        print("-" * 52)

        choice = input("\nSelect an option: ").strip()

        try:
            if choice == "1":
                create_repository(username)

            elif choice == "2":
                repo = repository_name()
                if repo:
                    if repository_exists(username, repo):
                        source = directory_path()
                        if source:
                            synchronize(username, repo, source)
                    else:
                        print("Repository not found or inaccessible.")

            elif choice == "3":
                delete_repository(username)

            elif choice == "4":
                list_repositories(username)

            elif choice == "5":
                repository_information(username)

            elif choice == "6":
                execute([
                    "gh", "api", "user"
                ], capture=False)

            elif choice == "7":
                logout()
                username = login()

                if not username:
                    print("Login required to continue.")
                    break

            elif choice == "0":
                print("\nThank you for using GitHub Manager!")
                break

            else:
                print("Invalid option.")

        except KeyboardInterrupt:
            print("\nOperation interrupted.")

        except Exception as e:
            print("\nUnexpected error:", e)

        pause()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nProgram stopped safely.")
    except Exception as e:
        print("\nFatal error:", e)
        input("Press Enter to exit...")
