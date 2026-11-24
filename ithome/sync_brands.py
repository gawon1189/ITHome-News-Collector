"""Validate and copy the local brand dictionary into the cloud build source."""
import argparse
from pathlib import Path
from brand_dictionary import DEFAULT_PATH, load_brands


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check equality without writing")
    args = parser.parse_args()
    load_brands()
    parent = Path(__file__).resolve().parent.parent
    cloud = parent / "ithome-cloud" if (parent / "ithome-cloud/job.py").is_file() else parent
    if not (cloud / "job.py").is_file():
        parser.exit(1, "클라우드 소스를 찾지 못했습니다. 상위 폴더 또는 ithome-cloud/의 job.py를 확인하세요.\n")
    target = cloud / "config/brands.json"
    if args.check:
        if not target.exists() or DEFAULT_PATH.read_bytes() != target.read_bytes():
            parser.exit(1, "사전이 다릅니다. python sync_brands.py 로 동기화하세요.\n")
        print("로컬·클라우드 브랜드 사전 일치")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(DEFAULT_PATH.read_bytes())
        print(f"동기화 완료: {target}\n클라우드 반영에는 이미지 재빌드·배포가 필요합니다.")


if __name__ == "__main__":
    main()
