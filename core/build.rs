//! 版を src-tauri/Cargo.toml から読む(版を書く所を 1 つにする)
fn main() {
    let path = "../src-tauri/Cargo.toml";
    println!("cargo:rerun-if-changed={path}");
    let text = std::fs::read_to_string(path).expect(path);
    let version = text.lines().find_map(|l| l.strip_prefix("version = \"")?.strip_suffix('"')).expect("version");
    println!("cargo:rustc-env=COIL_VERSION={version}");
}
