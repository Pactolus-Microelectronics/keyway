//! The empty template for a new card.

/// Why a card cannot get a new name.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum UnbrandError {
    /// The buffer is shorter than 1,024 bytes.
    ShortImage,
    /// The name is empty, too long, or not printable ASCII.
    Name,
}

fn printable(c: &u8) -> bool {
    (0x20..0x7F).contains(c)
}

/// Turn a template card into a card for a module that has no registered maker:
/// clears the maker, factory, date, serial number and maker-specific bytes, and
/// writes a new model name. The base checksum does not cover these bytes.
///
/// # Errors
/// The name needs 1 to 30 printable ASCII characters.
pub fn unbrand(image: &mut [u8], model: &[u8]) -> Result<(), UnbrandError> {
    if image.len() < 1024 {
        return Err(UnbrandError::ShortImage);
    }
    if model.is_empty() || model.len() > 30 || !model.iter().all(printable) {
        return Err(UnbrandError::Name);
    }
    image[512..521].fill(0);
    image[521..551].fill(b' ');
    image[521..521 + model.len()].copy_from_slice(model);
    image[551] = 0;
    image[555..640].fill(0);
    Ok(())
}
