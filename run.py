#!/usr/bin/env python3
import argparse
import json
import sys
from pathlib import Path

import config
from llm import LLMClient
from agent import Agent
from prompt import build_system_prompt
from harness import load_instances, setup_repo, extract_patch, save_prediction
from log_utils import setup_logging


def run_instance(instance: dict, llm: LLMClient) -> dict:
    instance_id = instance["instance_id"]
    logger = setup_logging(instance_id, config.LOG_DIR)
    logger.info(f"Starting instance: {instance_id}")
    logger.info(f"Repo: {instance['repo']}, Base commit: {instance['base_commit'][:12]}")

    # Setup repo
    try:
        repo_path = setup_repo(instance, config.WORKDIR)
        logger.info(f"Repo ready at: {repo_path}")
    except Exception as e:
        logger.error(f"Failed to setup repo: {e}")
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

    return {
        "instance_id": instance_id,
        "patch": patch,
        "steps": agent.step,
        "final_response": final_response[:500],
    }


def main():
    parser = argparse.ArgumentParser(description="SWE-bench Coding Agent")
    parser.add_argument("--instance", type=str, help="Single instance ID to run")
    parser.add_argument("--instance-file", type=str, help="File with instance IDs (one per line)")
    parser.add_argument("--limit", type=int, help="Max instances to run")
    parser.add_argument("--output", type=str, default="predictions.jsonl", help="Output predictions file")
    parser.add_argument("--dataset", type=str, default=config.DATASET_NAME, help="Dataset name")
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
    print(f"Running {len(instances)} instance(s)")

    # Init LLM
    llm = LLMClient(
        base_url=config.MODEL_URL,
        model=config.MODEL_NAME,
        max_tokens=config.MAX_TOKENS,
        temperature=config.TEMPERATURE,
    )

    # Run
    results = []
    for i, inst in enumerate(instances):
        print(f"\n[{i + 1}/{len(instances)}] {inst['instance_id']}")
        result = run_instance(inst, llm)
        results.append(result)

        # Save prediction
        save_prediction(result["instance_id"], result["patch"], args.output, config.MODEL_NAME)
        print(f"  Steps: {result.get('steps', '?')}, Patch: {len(result['patch'])} chars")

    # Summary
    print(f"\n{'=' * 50}")
    print(f"Completed: {len(results)} instances")
    patched = sum(1 for r in results if r["patch"])
    print(f"Generated patches: {patched}/{len(results)}")
    print(f"Predictions saved to: {args.output}")


if __name__ == "__main__":
    main()
