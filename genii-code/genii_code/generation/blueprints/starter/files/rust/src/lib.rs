//! @{title}.

/// Name and version, used by the smoke test.
pub fn about() -> String {
    format!("{} {}", env!("CARGO_PKG_NAME"), env!("CARGO_PKG_VERSION"))
}

#[cfg(test)]
mod tests {
    use super::about;

    #[test]
    fn about_names_the_project() {
        assert_eq!(about(), "@{dist} 0.1.0");
    }
}
