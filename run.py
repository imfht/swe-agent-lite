#!/usr/bin/env python3
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import config
from llm import LLMClient
from agent import Agent
from prompt import build_system_prompt
from harness import load_instances, setup_repo, extract_patch, save_prediction, cleanup_worktree
from log_utils import setup_logging


def run_instance(instance: dict, llm: LLMClient, output_path: str) -> dict:
    instance_id = instance["instance_id"]
    logger = setup_logging(instance_id, config.LOG_DIR)
    logger.info(f"Starting instance: {instance_id}")
    logger.info(f"Repo: {instance['repo']}, Base commit: {instance['base_commit'][:12]}")

    # Setup repo (worktree)
    try:
        repo_path = setup_repo(instance, config.WORKDIR)
        logger.info(f"Repo ready at: {repo_path}")
    except Exception as e:
        logger.error(f"Failed to setup repo: {e}", exc_info=True)
        save_prediction(instance_id, "", output_path, config.MODEL_NAME)
        return {"instance_id": instance_id, "patch": "", "error": str(e)}

    # Parse FAIL_TO_PASS tests
    fail_to_pass = None
    if instance.get("FAIL_TO_PASS"):
        try:
            fail_to_pass = json.loads(instance["FAIL_TO_PASS"])
        except (json.JSONDecodeError, TypeError):
            pass

    # Build prompt
    system_prompt = build_system_prompt(
        problem_statement=instance["problem_statement"],
        repo_name=instance["repo"],
        repo_path=repo_path,
        hints_text=instance.get("hints_text", ""),
        fail_to_pass=fail_to_pass,
    )

    # Run agent
    agent = Agent(
        llm=llm,
        system_prompt=system_prompt,
        cwd=repo_path,
        max_steps=config.MAX_STEPS,
        context_token_limit=config.CONTEXT_TOKEN_LIMIT,
        logger=logger,
    )

    try:
        final_response = agent.run()
        logger.info(f"Agent finished in {agent.step} steps")
    except Exception as e:
        logger.error(f"Agent error: {e}", exc_info=True)
        final_response = f"ERROR: {e}"

    # Extract patch
    patch = extract_patch(repo_path)
    logger.info(f"Patch length: {len(patch)} chars")
    if patch:
        logger.info(f"Patch preview:\n{patch[:500]}")

    # Save prediction immediately
    save_prediction(instance_id, patch, output_path, config.MODEL_NAME)

    # Cleanup worktree to save disk
    try:
        cleanup_worktree(instance, config.WORKDIR)
    except Exception:
        pass

    return {
        "instance_id": instance_id,
        "patch": patch,
        "steps": agent.step,
    }


def main():
    parser = argparse.ArgumentParser(description="SWE-bench Coding Agent")
    parser.add_argument("--instance", type=str, help="Single instance ID to run")
    parser.add_argument("--instance-file", type=str, help="File with instance IDs (one per line)")
    parser.add_argument("--limit", type=int, help="Max instances to run")
    parser.add_argument("--output", type=str, default="predictions.jsonl", help="Output predictions file")
    parser.add_argument("--dataset", type=str, default=config.DATASET_NAME, help="Dataset name")
    parser.add_argument("--workers", type=int, default=1, help="Number of parallel workers")
    parser.add_argument("--skip-existing", action="store_true", help="Skip instances already in output file")
    args = parser.parse_args()

    # Determine which instances to run
    instance_ids = None
    if args.instance:
        instance_ids = [args.instance]
    elif args.instance_file:
        instance_ids = Path(args.instance_file).read_text().strip().splitlines()

    print(f"Loading dataset: {args.dataset}")
    instances = load_instances(args.dataset, instance_ids=instance_ids)
    if args.limit:
        instances = instances[: args.limit]

    # Skip existing
    if args.skip_existing and Path(args.output).exists():
        with open(args.output) as f:
            done_ids = {json.loads(l)["instance_id"] for l in f if l.strip()}
        before = len(instances)
        instances = [inst for inst in instances if inst["instance_id"] not in done_ids]
        print(f"Skipping {before - len(instances)} already completed, {len(instances)} remaining")

    print(f"Running {len(instances)} instance(s) with {args.workers} worker(s)")

    # Init LLM (shared across threads - OpenAI client is thread-safe)
    llm = LLMClient(
        base_url=config.MODEL_URL,
        model=config.MODEL_NAME,
        max_tokens=config.MAX_TOKENS,
        temperature=config.TEMPERATURE,
    )

    start_time = time.time()
    completed = 0
    patched = 0

    if args.workers <= 1:
        # Sequential
        for i, inst in enumerate(instances):
            print(f"\n[{i + 1}/{len(instances)}] {inst['instance_id']}")
            result = run_instance(inst, llm, args.output)
            completed += 1
            if result["patch"]:
                patched += 1
            elapsed = time.time() - start_time
            print(f"  Steps: {result.get('steps', '?')}, Patch: {len(result['patch'])} chars "
                  f"[{completed}/{len(instances)}, {patched} patched, {elapsed:.0f}s elapsed]")
    else:
        # Parallel
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {
                pool.submit(run_instance, inst, llm, args.output): inst
                for inst in instances
            }
            for future in as_completed(futures):
                inst = futures[future]
                try:
                    result = future.result()
                    completed += 1
                    if result["patch"]:
                        patched += 1
                    elapsed = time.time() - start_time
                    rate = completed / elapsed * 3600 if elapsed > 0 else 0
                    eta = (len(instances) - completed) / (completed / elapsed) if completed > 0 else 0
                    print(f"[{completed}/{len(instances)}] {result['instance_id']}: "
                          f"steps={result.get('steps', '?')}, patch={len(result['patch'])}c "
                          f"[{patched} patched, {elapsed:.0f}s, ~{eta:.0f}s left]")
                except Exception as e:
                    completed += 1
                    print(f"[{completed}/{len(instances)}] {inst['instance_id']}: ERROR {e}")

    elapsed = time.time() - start_time
    print(f"\n{'=' * 60}")
    print(f"Completed: {completed}/{len(instances)} in {elapsed:.0f}s ({elapsed/60:.1f}min)")
    print(f"Generated patches: {patched}/{completed} ({patched/completed*100:.0f}%)" if completed else "")
    print(f"Predictions saved to: {args.output}")


if __name__ == "__main__":
    main()
